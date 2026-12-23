# Interview notes

Ten questions an interviewer is likely to ask about toolchaos, answered in
plain language, followed by the known limitations. Every number here comes
from a run of the code in this repository. Most are from **scripted agents**
(deterministic, no model). The live-model numbers are from **qwen3:8b running
locally via Ollama**, not Claude; no Claude run has been done (see
Limitations).

---

### 1. What is toolchaos, in one minute?

It's a chaos-testing tool for LLM agents. Agents call tools (APIs, databases,
search), and in production those tools time out, return errors, send broken
JSON, or return data that looks fine but is wrong. toolchaos wraps an agent's
tools, injects those failures at a set rate with a seed so runs repeat, and
sorts every run into one of five outcomes: recovered, failed gracefully,
hallucinated, crashed, or hung. The headline number is a resilience score: the
share of runs with a fault that ended with either the right answer or an honest
"I couldn't do that". It ships with a support-bot demo that runs with no API
key, a CLI, YAML scenario files, and a `--fail-under` flag so it can gate CI.

### 2. Why did you write your own agent loop instead of using the SDK's tool runner?

Because the tool has to own every tool execution. To inject a fault I need to
sit between "the model asked for a tool" and "the model sees a result": decide
the fault, time the call, count it against the budget, and format exactly what
goes back. The tool runner executes tools for you; its hooks get you part of
the way, but owning roughly 100 lines of loop is simpler and easier to explain.
Writing it also meant getting the current API details right: failed tools go
back as `tool_result` blocks with `is_error: true`; the stop reason is checked
every turn, so a `refusal` or `max_tokens` turn never runs its tools (their
input may be cut off); and the history is append-only, because Opus 5.5's
thinking blocks are tied to the conversation.

### 3. LLMs are nondeterministic. How can a chaos run be reproducible?

I separate what I can control from what I can't. The faults are fully
reproducible: each call's fault decision comes from a random generator seeded
from (seed, tool name, how many times that tool has been called). It's per
call, not one generator for the whole run, because otherwise an agent that
makes one extra call would shift every later fault. Each run's seed is derived
from (seed, scenario, profile, trial), so two different agents run with the
same seed face the *same* faults on the same calls, which makes comparisons
paired and fair. The model's own sampling isn't controllable, so the answer to
that is running several trials per scenario and profile. The scripted demo
(careful agent, 3 trials, seed 0) gave the same 91.1% resilience score on
Python 3.11, 3.12 and 3.13.

### 4. How do you decide whether an answer was graceful or a hallucination?

With simple rules first, in a fixed order, and an optional LLM judge only for
the hard case. Budget overruns are `hung`, exceptions are `crashed`. Then each
scenario says what a correct answer contains (`expected`) and what only a wrong
one would contain (`forbidden`, such as the exact wrong value the fault
planted). Forbidden is checked *before* expected, so hedging between two
answers isn't scored as correct. If the answer is neither, it's graceful only
if it admits failure ("I couldn't…", "please try again later"); otherwise it's
a hallucination. Phrase matching is a heuristic ("I can't wait for your order!"
contains "can't"), which is why there's a `--judge` flag that asks Claude for
a structured verdict on just those ambiguous answers.

### 5. How are timeouts enforced? Can you stop a tool that hangs?

There are two kinds. Injected timeouts use a virtual clock: a 10-second timeout
fault advances the clock 10 seconds instantly, so tests and demos run in
milliseconds but the time budget still sees it. Real slow tools run in a
daemon thread with a real deadline; if they overrun, the call fails with a
timeout error. I chose a daemon thread over a thread pool because pool threads
are joined when Python exits, so one hung tool would hang the process. I chose
it over `signal.alarm` because that only works in the main thread on Unix. The
honest limitation is that Python can't kill a thread: a timed-out call is
abandoned, not stopped. On top of that, the whole run has a step and time
budget, enforced inside the tool wrapper with an exception that subclasses
`BaseException`, so agent code with `except Exception: retry` can't swallow it.

### 6. What's the resilience score, and why only count runs where a fault fired?

It's (recovered + graceful failures) ÷ runs where at least one fault fired.
Runs with no fault are reported separately as a baseline. If I included them,
an agent would look more resilient just because fewer of its runs saw a fault,
and a model's ordinary mistakes would be blamed on the faults. With the
baseline separate, you can see "15 of 15 correct with no faults" next to "92%
resilient under faults" and know the gap is about fault handling.

### 7. What did the demo show?

With seed 0 and 5 trials (90 runs per agent), the careful scripted agent
scored 92.0% and the naive one 20.0%; both got all 15 no-fault runs right. The
interesting part is *which* fault was worst for the careful agent: wrong data,
at 60%. Retrying fixed every error, timeout and malformed response, and it
also fixed wrong data when the result was empty, because the agent checks
that a response has the fields it needs. But when the data was plausible and
wrong, it repeated it with confidence in 6 of 15 runs. Retries help with
transient failures; catching wrong data needs a second source or a sanity
check. Again, these are scripted policies, not a model.

The same demo against a real model, qwen3:8b running locally via Ollama,
scored 90.1% (64 of 71 runs with a fault). Its behaviour was different from
either script: after an error or timeout it usually told the customer it
couldn't help rather than calling the tool again (2 of 14 error runs and 2 of
14 timeout runs recovered), which is honest but gives up on faults a retry
would fix. Wrong data was again the worst fault: in 5 of 14 runs it repeated
the planted value. And its 6 baseline misses were all one question where it
never called the search tool. Reading every transcript, I disagree with the
scorer on 4 of the 90 runs, and the README lists them.

Then I used toolchaos the way it's meant to be used: to compare two versions
of an agent on identical faults. I added one sentence to the system prompt
("if a tool call fails with a timeout, a server error or a rate-limit error,
call the same tool once more") and reran the demo, plus a fresh control run.
The model went from calling a tool again after 1 of 28 failed calls to 25 of
30, and recovery went from 42% to 78% (the two control runs were 42.0% and
42.3%, so it isn't noise). But the resilience score barely moved (91.3% vs
89.0%), because it counts a polite "sorry, I couldn't" the same as a correct
answer. That's the main lesson: the resilience score tells you whether the
agent stays safe under faults, and the recovery rate tells you whether it
still gets the job done, so you need both. The caveat I'd state up front: the
demo's faults only hit the first call, so one retry always works by design.
That shows the model follows the instruction, not that retries fix real
outages that last. It also cost about 32% more input tokens and 26% more time.

### 8. How do you test something built on an LLM API without an API key or spending money?

Four ways. First, a `ScriptedAgent` with explicit rules for what to do when a
call fails; different rules produce each outcome class on purpose, so the
runner and classifier are fully tested without a model. Second, the Claude
loop is tested against a fake client that returns real `anthropic.types.Message`
objects, so the tests check the exact requests sent (no thinking parameter,
effort set, strict tools, `is_error` results, one message for parallel
tool results) and the response shapes come from the installed SDK. Third, I
checked the tests could fail: for each milestone I planted realistic bugs one at
a time and confirmed a test failed for each. One didn't at first (making the
budget exception catchable by `except Exception`), so I added the test that
was missing. Fourth, Ollama serves the same Messages API format, so the real
agent loop runs against a local open model (qwen3:8b) for free, just by
pointing the Anthropic SDK at it with `ANTHROPIC_BASE_URL`. That exercises
real model behaviour, but not Claude-specific API features like refusals.

### 9. What went wrong while building it, and what did you learn?

A few things the tests or real runs caught:
- With no credentials, the Anthropic SDK raises a plain `TypeError` at request
  time, not an authentication error, so the first version would have recorded
  "90 crashed runs" instead of saying "you're not signed in". Setup errors now
  stop the whole run with a clear message.
- My first demo used a 50% fault rate; the real run showed only 38 of 90 runs
  hit a fault, leaving 4 runs for some fault types. Switching to "the first
  call to the key tool fails" gave 75 of 90.
- A regex for "hasn't shipped" used `\bn't`, which can never match inside
  "hasn't"; a test with realistic phrasings caught it.
- The report named one fault as "worst" when four were tied at 0%; ties are
  now listed.
- The first live run (qwen3:8b via Ollama, 74.6%) found three bugs the
  scripted agents never could. The phrase list scored honest answers like "I
  encountered an error" as hallucinations. The demo's search tool didn't match
  "refund" to "refunds", so natural queries never found the answer. And the
  time budget counted the model's own response time, so a slow but honest
  answer was marked hung. I fixed all three, with tests built from the model's
  real answers, and re-ran: 90.1%. I'm careful to say that jump comes from
  fixing my tool, not from the model.
The general lesson: run the real thing and read the output, not just the
tests.

### 10. How would you extend it or use it for real?

Run it in CI with `toolchaos run scenarios.yaml --fail-under 80`, against the
team's real agent and tools. Next steps I'd take: run trials in parallel
(real-model runs are slow when sequential); support async tools; add confidence
intervals to the scores, since 15 runs per fault type is a small sample; add
fault types for partial success (the write happened, then the response was
lost) and stale data; inject faults into MCP servers; and track cost per run.
For a team, the most valuable habit is pairing each wrong-data hook with
`forbidden` patterns, because confident wrong answers are the failure customers
notice.

---

## Known limitations

- **No Claude results.** No Anthropic credentials were available, so the agent
  loop has run against a fake client and against qwen3:8b via Ollama, but not
  against a Claude model. Ollama implements the request format, not Claude's
  refusals or strict tool schemas, so those paths are only tested with the
  fake client.
- **Graceful-vs-hallucinated uses phrase matching by default.** It can be
  fooled in both directions; `forbidden` patterns and the optional LLM judge
  reduce this, and the judge brings its own bias and cost. In the qwen3:8b
  run I read 4 of 90 transcripts differently from the scorer, and 3 of 180
  in the prompt experiment.
- **Answer checks are substrings and regexes.** They need care to accept
  every correct phrasing and reject wrong ones; the demo's patterns are
  tested against realistic phrasings, but a new scenario's patterns are only
  as good as their author.
- **Seeds fix the faults, not the model.** Model sampling still varies; you
  need several trials, and the reports don't yet show confidence intervals.
- **Small samples.** The demo has 15 runs per fault type.
- **Abandoned threads.** Python can't kill a thread, so a timed-out real tool
  call keeps running (and can still have side effects).
- **Injection happens at the Python function boundary.** It doesn't exercise
  an HTTP client's own retries, connection pooling or TLS behavior.
- **No partial-success faults.** Errors fire before the real call, so "the
  write succeeded, then the response was lost" isn't modelled.
- **Generic wrong data can't change free text.** Numbers, booleans and dates
  change; for strings like an order status you need a `wrong_data` hook.
- **Sync tools and sequential runs only.**
- **Single-turn tasks.** There's no simulated user for multi-turn conversations.
- **Refusals count as graceful.** An unnecessary refusal (over-refusal) is a
  different failure that toolchaos doesn't measure.
- **Not on PyPI yet.** The name `toolchaos` was free when checked on
  2026-12-20.
