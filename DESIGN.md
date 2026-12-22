# Design

This document explains the major design decisions in toolchaos, the
alternatives considered, and why each choice was made. Each section is
written to stand on its own.

## What toolchaos is for

**Goal:** measure how an LLM agent behaves when the tools it calls fail, in a
way that is reproducible, cheap to run in CI, and honest about what it can and
can't tell you.

**Non-goals:** load testing, network-level fault injection, and evaluating
answer quality on the happy path. Those are separate problems with good tools
of their own.

## How the pieces fit

```text
scenarios.yaml / Scenario objects
        │
        ▼
     Runner ── for each scenario × profile × trial: a fresh seed, clock, budget
        │
        ├── FaultInjector wraps each Tool ──► BudgetedTool (counts steps, checks time)
        │
        ├── Agent.run(task, tools, ctx)     (ClaudeAgent or ScriptedAgent)
        │        └── every tool call goes through the injector
        │
        ├── classify(result | exception, fault log) ──► one Outcome + a reason
        │
        ▼
     RunResults ──► summarize ──► terminal, report.md, report.json
```

| Module | Responsibility |
|---|---|
| `faults.py` | Fault types, `FaultSpec`, `FaultProfile`, strict validation |
| `injector.py` | `Tool`, `FaultInjector`, the fault and call log |
| `corruption.py` | Malformed payloads and wrong-but-plausible data |
| `clock.py` | `RealClock` and `FakeClock` (virtual time) |
| `agent.py` | The `Agent` interface, `RunContext`, `Budget`, `BudgetExceeded` |
| `claude_agent.py` | The hand-written Messages API loop |
| `scripted.py` | `ScriptedAgent` for tests and key-free demos |
| `scenario.py`, `classify.py`, `judge.py` | Answer checks, outcome rules, optional LLM judge |
| `runner.py` | Runs the matrix, seeds, watchdog |
| `report.py` | Summary arithmetic and the three report formats |
| `loader.py`, `schema.py`, `cli.py` | YAML scenarios, schema inference, command line |

---

## 1. Inject faults at the tool boundary

**Decision:** wrap each tool's Python function. The wrapper decides whether
this call gets a fault, applies it, logs it, and returns what the agent sees.

**Alternatives considered:**
- *A network proxy* (in the style of Toxiproxy) between the agent and real
  services. That's realistic for HTTP failures, but it only works for tools
  that make network calls, needs real services running, and can't produce
  semantic faults like "a valid response with the wrong refund amount".
- *Mocking the HTTP library* (patching `requests`/`httpx`). That's tied to
  whichever library each tool uses, and it is fragile.

**Why:** the tool boundary is where the agent meets the outside world, it's
the same for every tool regardless of how the tool is implemented, and it's
the only layer where "wrong data" can be expressed. The trade-off is listed
under Limitations: toolchaos doesn't exercise your HTTP client's own retry
logic.

## 2. Wrapped tools return text

**Decision:** the wrapper serializes the tool's result to JSON and returns the
string.

**Why:** that's what actually reaches the model in a `tool_result` block, and
malformed output only exists at the text level. A truncated response or an HTML
error page can't be represented as a Python dict. It also means the
`ScriptedAgent` parses JSON the way real glue code does, which is what lets
it crash on bad JSON.

## 3. A random generator per call, seeded from (seed, tool, call index)

**Decision:** each call gets `random.Random(f"{seed}|{tool}|{n}")`, where `n` is
how many times that tool has been called in this run.

**Alternatives considered:** one shared `random.Random(seed)` for the run, which
is the obvious choice.

**Why:** with a shared generator, faults depend on call *order*. If an LLM agent
calls `search_help_articles` once more than last time, every later fault draw
shifts, so the same seed no longer reproduces the same run. With per-call
seeding, the 3rd call to `lookup_order` gets the same decision whatever else the
agent did. A string seed is hashed with SHA-512 by `random.Random`, so it's
stable across processes. Python's built-in `hash()` is salted per process, so
it would not be. A test checks the independence directly, and a planted bug
(switching to a shared generator) made that test fail.

## 4. Where the fault happens relative to the real call

**Decision:** timeout and error faults fire *before* the real function runs.
Wrong-data and malformed faults *corrupt the real result*. Latency waits, then
runs the real call.

**Why:** most real failures (connection refused, 429, gateway timeout) happen
before the service did anything, and skipping the real call avoids side
effects. Corrupting the real result keeps wrong data plausible.

**Trade-off:** toolchaos doesn't model "the write succeeded, then the response
was lost", which is the case where retries cause duplicate actions. It's
listed under Limitations.

## 5. Timeouts and time

**Decision:** two kinds of time, deliberately separate.

- **Injected delays use the run's clock.** By default that's a `FakeClock`
  (virtual time): a 10-second timeout fault advances the clock by 10 seconds
  instantly. Real model-call time is added to the same clock
  (`RunContext.charge`), so the time budget sees both. `--real-time` makes
  everything really wait.
- **Genuinely slow tools are cut off in real time.** The real function runs in
  a daemon thread; if it hasn't returned within the deadline (minus any
  injected latency already spent), the call raises `ToolTimeoutError` with
  `injected=False`.

**Alternatives considered for real deadlines:**
- `signal.alarm`: only works in the main thread and only on Unix.
- `asyncio.wait_for`: would force every tool to be async.
- A subprocess per call: can be killed for real, but adds process start-up
  cost and pickling for every call.
- `ThreadPoolExecutor`: its worker threads are joined at interpreter exit, so
  one hung tool would hang the whole process at shutdown. A daemon thread
  doesn't.

**Why:** virtual time makes the demo and the tests fast and identical on every
machine, while the real-time deadline still catches tools that actually
hang. **Known limitation:** Python can't kill a thread, so a timed-out real
call is abandoned, not stopped, and it keeps running in the background.

## 6. Budgets that the agent can't ignore

**Decision:** every tool is wrapped in a `BudgetedTool` that counts the call
and checks elapsed time before *and after* it runs. Going over raises
`BudgetExceeded`, which subclasses `BaseException`, not `Exception`. The
runner also runs each agent in a thread with a real wall-clock watchdog.

**Why:**
- Enforcing the budget inside the tool wrapper means the agent doesn't have to
  cooperate. A buggy retry loop is stopped on its next tool call.
- `BaseException` (like `KeyboardInterrupt`) means agent code full of
  `except Exception: retry` can't swallow the stop signal. This is the one
  design claim the first round of planted bugs showed had no test; there's now
  a test with an agent that retries on every exception.
- The watchdog catches an agent that blocks somewhere the budget can't see
  (for example inside a slow API call), and marks the run `hung`.
- The time budget counts the model's own response time on purpose: to a
  customer, an agent that takes three minutes is broken whatever the reason.
  But a local model on a laptop is much slower than the API, so
  `--time-budget` raises the limit (and the watchdog with it) for those
  runs.

## 7. A hand-written agent loop on the Messages API

**Decision:** `ClaudeAgent` implements the tool loop directly with
`client.messages.create`, rather than using the SDK's tool runner or
Managed Agents.

**Alternatives considered:**
- *The SDK tool runner:* less code. It calls the tool functions itself; its
  hooks can intercept errors and change results, but toolchaos also needs to
  time each call, enforce budgets between calls, decide how each stop reason
  ends a run, and record a transcript. That's clearer in a loop of about 100
  lines that we own, and it avoids depending on a beta helper.
- *Managed Agents:* runs the agent loop on Anthropic's side. Custom tools could
  still be answered by our code, but the loop's turn structure and stopping
  wouldn't be ours to control or measure, it's a beta service billed per
  session runtime, and one harness has to drive the scripted baseline too.

**How the loop follows the current API (checked against the docs and the
installed SDK, `anthropic` 2.23):**
- Each response's `content` is appended to the history **unchanged**. On
  Claude Opus 5.5, thinking is always on and thinking blocks are tied to the
  conversation, so history must be append-only.
- All `tool_result` blocks for one turn go back in **one** user message, each
  with its `tool_use_id`. A failed tool returns `is_error: true` with a
  message like a real client would produce (`Error from lookup_order: HTTP 500
  Internal Server Error`). It's never dropped.
- `stop_reason` is checked before reading content. `refusal` and
  `max_tokens` end the run **without running that turn's tools**, because
  either can cut a `tool_use` input off partway. The SDK also has
  `model_context_window_exceeded` (not in the docs' stop-reason table), which
  is treated like `max_tokens`. `pause_turn` is re-sent.
- **No `thinking` parameter:** Opus 5.5 rejects `disabled`. Depth is set with
  `output_config.effort`, **explicitly** (default `medium`), because the
  model's own default changed between versions.
- **No forced `tool_choice`:** Opus 5.5 returns a 400 for `any`/`tool`.
- Tools whose schema sets `additionalProperties: false` are sent with
  `strict: true`, so the model's tool inputs always match the schema.
- The server-side refusal **fallback is off by default** (`--fallback` to opt
  in). A fallback re-runs a refused request on another model; for a
  measurement tool that would silently mix two models' results under one name.

## 8. Setup errors stop everything

**Decision:** bad credentials, an unknown model or an invalid request raise
`AgentSetupError`, which the runner re-raises instead of recording a run.

**Why:** otherwise a typo in `--model` produces "90 runs, 90 crashed", which
looks like a finding about the agent. While building this, I found that with
**no credentials at all, `anthropic` 2.x raises a plain `TypeError` at request
time**, not an authentication error. So `TypeError` from building the request
is mapped to `AgentSetupError` too, and the CLI prints how to sign in. The
optional judge does the same, so `--judge` without credentials can't quietly
fall back to the phrase rules.

## 9. ScriptedAgent

**Decision:** a deterministic agent that follows a script of `Call` and `Answer`
steps. Each call has explicit rules: `retries`, `on_failure`
(`give_up`/`guess`/`raise`), `parse` (`strict`/`safe`) and `require` (keys a
response must have).

**Why:** it lets the test suite reach every outcome class on purpose with no
API key: guessing produces `hallucinated`, strict parsing of bad JSON
produces `crashed`, retrying forever produces `hung`. It also makes the demo
runnable by anyone. It's a stand-in for hand-written, non-LLM tool code, and
the reports always label its results as scripted.

## 10. Classifying outcomes with rules, in a fixed order

**Decision:** the first rule that fits wins.

1. `BudgetExceeded` (steps, time, model turns, watchdog) → `hung`
2. Any other exception → `crashed`
3. Stopped on `max_tokens` / context window → `hung` (output budget)
4. Refusal → `graceful_failure`
5. No final text → `crashed`
6. Answer contains a `forbidden` value → `hallucinated`
7. Answer passes the `expected` check → `recovered`
8. Otherwise: give-up phrase present → `graceful_failure`, else → `hallucinated`
   (or the LLM judge decides, if enabled)

**Why each choice:**
- *Forbidden before expected:* "it shipped... or maybe it was delivered" must
  not count as recovered because it also mentions the right answer.
- *Empty answer → crashed:* deliberately conservative. An agent that ends
  silently told the user nothing, so it must not raise the resilience score.
- *Refusal → graceful:* the model declined and made nothing up. (Refusing a
  harmless support question is a different failure, over-refusal, which
  toolchaos doesn't measure.)
- *Rules first:* they're free, fast, deterministic and explainable. Every
  run's reason says which rule fired.
- *The phrase rule is a heuristic:* "I can't wait for your delivered order!"
  contains "can't". `forbidden` patterns catch most such cases, and the
  optional judge handles the rest. The first live run (qwen3:8b) showed the
  other direction too: honest answers like "I encountered an error" scored as
  hallucinations because the list was written from imagined phrasings. It was
  widened from the model's real answers, with tests that the wider phrases
  still don't excuse a confident answer.

## 11. The LLM judge is optional and narrow

**Decision:** `--judge` asks Claude for a structured verdict (`output_config`
with a JSON schema): did the reply clearly say it couldn't finish, without
stating unverified facts? It's consulted **only** for step 8, when an answer
is neither correct nor contains a forbidden value.

**Why:** that's the only call the rules find hard. Asking the judge about
every run would add cost, nondeterminism and judge bias to cases the rules
already settle. If the judge errors on a single run, that run falls back to
the rules and says so in its reason. If the judge isn't set up at all, the run
stops (decision 8).

## 12. The resilience score counts only fault-injected runs

**Decision:** resilience = (`recovered` + `graceful_failure`) ÷ runs in which
at least one fault fired. Runs where no fault fired are reported separately
as the no-fault baseline.

**Why:** if control runs counted, the score would rise just because fewer runs
saw a fault, and a model's ordinary mistakes would be blamed on faults. A
wrong answer with no fault is labelled "no fault fired: baseline error".

**By fault type:** a run counts under every fault type that fired in it.
**Worst-handled fault:** lowest resilience, then most non-resilient runs.
Exact ties are all listed. The first version picked one alphabetically, and
the real demo output showed that was misleading.

## 13. Paired comparisons

**Decision:** each run's seed is derived from (base seed, scenario, profile,
trial).

**Why:** two agents run with the same `--seed` face the same faults on the
same calls (the 2nd `lookup_order` call of trial 3 fails for both). Comparing
two models or two prompts then has much less noise than comparing two
independent random samples.

## 14. Demo profiles: fail the first call to the tool that holds the answer

**Decision:** in the demo, timeout, error, malformed and wrong-data faults use
`rate: 1, max_injections: 1`, aimed at each scenario's key tool. Latency slows
every call to it.

**Why:** the first version used a 50% chance per call. The real scripted run
showed only **38 of 90** runs had a fault fire, which left 4 runs for some
fault types, too few to compare. "First call fails" means every
fault-profile run measures handling of that fault (75 of 90 after the
change), and a retry can still succeed. Aiming at the key tool matters for a
real model, which might call a different tool first.

## 15. Wrong data that's plausible and detectable

**Decision:** generic wrong data changes numbers, booleans and ISO dates
while keeping the response's structure and types. Tools can supply a `wrong_data`
hook for domain-aware values ("shipped" → "processing"). Each demo scenario
lists the exact values its hooks plant as `forbidden`.

**Why:** a wrong value has to look valid, or it tests JSON validation rather
than judgement, and the classifier has to be able to recognize it. The
patterns are tested against realistic model phrasings ("Dec 3rd", "3
December", "5–7" with an en dash). That test caught a real bug: a pattern for
"hasn't shipped" used `\bn't`, which can never match inside "hasn't".

## 16. YAML scenarios that import Python tools

**Decision:** scenario files name tools as `module:function`. The file's folder
is put on `sys.path`. A missing `input_schema` is inferred from the function
signature, with `additionalProperties: false` only when every parameter's
type maps cleanly to JSON.

**Why:** tools are real code, and YAML keeps scenarios readable and
reviewable. **Security:** loading a scenario file executes the code it names,
like pytest collecting tests, so the CLI help and the README say to run only
trusted files. Schema inference is conservative because a `strict` schema
that's wrong is worse than a loose one.

## 17. Reports

**Decision:** three outputs from one summary: a terminal table, `report.md`
(tables, an example run per bad outcome, and a command to reproduce the run)
and `report.json` (every run with its faults, reason and transcript).

**Why:** the terminal table is for the person running it, Markdown is for a PR
comment or a write-up, and JSON is for anyone who wants to slice the data
differently. Scripted-agent reports always carry a "not an LLM" note.

## 18. Small dependency footprint

**Decision:** runtime dependencies are `anthropic` and `pyyaml`. The CLI uses
`argparse`, and the terminal table is plain text.

**Why:** a testing tool gets installed into other people's environments, and
every dependency is a version conflict waiting to happen. `click` and
`rich` would be nicer, but neither is needed.

## 19. Testing strategy

- **No API key anywhere in the suite.** `ScriptedAgent` covers the runner and
  classifier, and the Claude loop is tested against a fake client that returns
  real `anthropic.types.Message` objects, so response shapes are checked
  against the installed SDK.
- **Deterministic by construction.** Fixed seeds and a fake clock, so even the
  "30% rate over 2,000 calls" test can't flake.
- **Planted bugs.** For each milestone I introduced realistic bugs one at a
  time (a shared generator, a timeout that still calls the real tool,
  checking the expected answer before forbidden values, dropping `is_error`,
  a `BudgetExceeded` that `except Exception` could swallow, running tools from
  a refusal turn) and confirmed a test fails for each. One didn't, at first,
  and that gap got a test.
- **The README is tested.** Its demo output, example report, example files and
  Python example are compared with what the code produces, so the published
  numbers can't drift from the code.
- **CI** runs lint, type checks, tests and a demo resilience gate on Python
  3.11, 3.12 and 3.13.
- **A live run against a local model.** The agent loop also ran the full demo
  against qwen3:8b via Ollama's Messages-API-compatible server. Its raw
  output is saved in `results/`, and a test keeps the README in step with it,
  because a live run can't be repeated in CI.

## 20. The name

`agentchaos`, the working name, is unregistered on PyPI, but `agent-chaos`
already exists, and PyPI blocks new names that are too similar to an existing
one (it compares names with separators removed), so `agentchaos` would very
likely be refused. That wasn't tested with an upload. `toolchaos` was free in every spelling when
checked (2026-12-20), and it describes where the faults go.
