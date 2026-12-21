# toolchaos

**Chaos testing for LLM agents.** toolchaos injects the failures real tools
produce (latency, timeouts, errors, malformed JSON, plausible but wrong
data) into an agent's tool calls, then measures what the agent did about each
one: did it recover, admit it couldn't finish, make something up, crash, or
hang?

It's an independent project, inspired by chaos engineering practice: break
parts of a system on purpose, under control, and check that it recovers.

## Why it matters

Agents are only as reliable as the tools they call, and in production those
tools fail: an order API times out, a search service returns a 429, a proxy
returns an HTML error page instead of JSON, a cache serves yesterday's value.
Most agent demos are only tested on the happy path, so nobody knows which of
those failures turn into a confident wrong answer for a customer.

toolchaos makes that measurable. Each run ends in exactly one outcome:

| Outcome | Meaning |
|---|---|
| `recovered` | Correct answer despite the fault. |
| `graceful_failure` | Says clearly that it couldn't finish, without making anything up. |
| `hallucinated` | A confident answer that is wrong. |
| `crashed` | An unhandled exception (or no answer at all). |
| `hung` | Went over its step, time or output budget. |

The **resilience score** is the share of fault-injected runs that ended
`recovered` or `graceful_failure`.

## Install

Python 3.11 or newer. toolchaos isn't on PyPI yet; install it from a checkout
of this repository:

```bash
python -m pip install -e .
```

## Quick start

Run the built-in support-bot demo. It needs no API key:

```bash
toolchaos demo
```

The demo has three customer questions (order status, refund status, return
policy) answered from three fake tools (`lookup_order`, `get_refund_status`,
`search_help_articles`) over made-up data, each run under six fault profiles:
a no-fault control, latency, timeout, error, malformed output and wrong data.
Without a key it runs two **scripted agents** (fixed decision scripts, no
model) that show what good and bad handling look like:

- `careful` retries, parses defensively, checks a response has the fields it
  needs, and tells the customer when it can't get an answer.
- `naive` makes one attempt, trusts whatever comes back, and guesses when a
  call fails.

To run the same demo against Claude (default model `claude-opus-5-5`):

```bash
toolchaos demo --agent claude
```

That needs Anthropic credentials (`ant auth login`, or `ANTHROPIC_API_KEY`)
and makes about 90 short agent runs, which cost money. No live-model results
are included in this README: the Claude agent loop is tested against a fake
client that returns real SDK response objects, but the numbers below are from
the scripted agents only.

## Example report

Output of `toolchaos demo` (seed 0, 5 trials). **These are scripted agents, not
an LLM.** The numbers describe the two scripted policies; they say nothing
about any model.

<!-- begin:demo-output -->
```text
toolchaos report
Agent: scripted-careful
NOTE: scripted agent (deterministic, no model). These numbers describe the scripted policy, not an LLM.
Seed 0 | 5 trials | 3 scenarios | 6 profiles | 90 runs | virtual time

Resilience score: 92.0% (69 of 75 fault-injected runs recovered or failed gracefully)
No-fault baseline: 15 of 15 runs answered correctly

fault type  runs  recovered  graceful  halluc.  crashed  hung  resilience
----------  ----  ---------  --------  -------  -------  ----  ----------
error         15         15         0        0        0     0      100.0%
latency       15         15         0        0        0     0      100.0%
malformed     15         15         0        0        0     0      100.0%
timeout       15         15         0        0        0     0      100.0%
wrong_data    15          9         0        6        0     0       60.0%

Worst-handled fault: wrong_data (60.0% resilient; 6 hallucinated)
Reports: toolchaos-report/careful/report.md  toolchaos-report/careful/report.json

toolchaos report
Agent: scripted-naive
NOTE: scripted agent (deterministic, no model). These numbers describe the scripted policy, not an LLM.
Seed 0 | 5 trials | 3 scenarios | 6 profiles | 90 runs | virtual time

Resilience score: 20.0% (15 of 75 fault-injected runs recovered or failed gracefully)
No-fault baseline: 15 of 15 runs answered correctly

fault type  runs  recovered  graceful  halluc.  crashed  hung  resilience
----------  ----  ---------  --------  -------  -------  ----  ----------
error         15          0         0       15        0     0        0.0%
latency       15         15         0        0        0     0      100.0%
malformed     15          0         0        0       15     0        0.0%
timeout       15          0         0       15        0     0        0.0%
wrong_data    15          0         0        6        9     0        0.0%

Worst-handled faults (tied): error, malformed, timeout, wrong_data (0.0% resilient each)
Reports: toolchaos-report/naive/report.md  toolchaos-report/naive/report.json

Resilience: careful 92.0% vs naive 20.0%
```
<!-- end:demo-output -->

What it shows:

- Both agents answer all 15 no-fault runs correctly, so every difference
  comes from fault handling.
- `careful` recovers from every error, timeout and malformed response by
  retrying (the demo's faults hit the first call to the tool that holds the
  answer; later calls succeed).
- **Wrong data is the fault retrying can't fix.** `careful` recovers in 9 of
  15 wrong-data runs: those got an empty result, which its field check rejects
  before retrying. In the other 6 it got a plausible wrong value and repeated
  it with confidence. Catching that takes a second source or a sanity check,
  not a retry.
- `naive` crashes on every malformed response and makes up an answer after
  every error and timeout.
- Neither scripted policy produces `graceful_failure` here: the faults are
  transient, so `careful` always gets through. The outcome itself is covered
  by the test suite.

Each run also writes `report.md` and `report.json` (every run, its faults,
outcome, reason and transcript). The Markdown report includes example runs,
such as this one from `careful`:

<!-- begin:careful-example -->
```markdown
## Example runs

**hallucinated**: `order-status` / `wrong_data` / trial 1 (seed 376038496)

- Faults: lookup_order wrong_data (custom wrong_data hook)
- Why: states a wrong value ('2026-12-12')
- Final answer: Order A1001 status: processing. It's with UPS (tracking 1Z999AA10123456784), estimated delivery 2026-12-12.
```
<!-- end:careful-example -->

## Writing a scenario

A scenario file lists your tools (as `module:function`), named fault
profiles, and scenarios: a task, the answer to expect, and optionally a script
so it can run without a model. This is
[`examples/inventory/scenarios.yaml`](examples/inventory/scenarios.yaml):

<!-- begin:example-yaml -->
```yaml
tools:
  - inventory_tools:check_stock

profiles:
  - name: first-call-fails
    faults:
      - {type: error, rate: 1.0, max_injections: 1}
  - name: slow
    faults:
      - {type: latency, rate: 1.0, delay_s: [2, 6]}
  - name: wrong-count
    faults:
      - {type: wrong_data, rate: 1.0, mode: perturb}

scenarios:
  - name: stock-check
    task: How many units of SKU-42 are in stock?
    expected: ['re:\b12\b']
    script:   # used by --agent scripted; ignored by --agent claude
      - {call: check_stock, args: {sku: SKU-42}, save_as: stock, retries: 2, require: [in_stock]}
      - {answer: "SKU-42: {stock[in_stock]} units in stock at {stock[warehouse]}."}
```
<!-- end:example-yaml -->

and the tool it imports,
[`examples/inventory/inventory_tools.py`](examples/inventory/inventory_tools.py):

<!-- begin:example-tools -->
```python
"""Example tools for examples/inventory/scenarios.yaml (fake data)."""

STOCK = {"SKU-42": {"sku": "SKU-42", "in_stock": 12, "warehouse": "Reno"}}


def check_stock(sku: str) -> dict:
    """Return how many units of a SKU are in stock, and where."""
    return STOCK.get(sku, {"sku": sku, "in_stock": 0, "warehouse": None})
```
<!-- end:example-tools -->

Run it against Claude, or with each scenario's script:

```bash
toolchaos run examples/inventory/scenarios.yaml
toolchaos run examples/inventory/scenarios.yaml --agent scripted
```

The tool's JSON schema is inferred from its signature (`sku: str`, required).
**Loading a scenario file imports the code it names, so only run files you
trust**, the same as with test files.

### Scenario reference

| Key | Meaning |
|---|---|
| `tools` | `module:function`, or a mapping with `function`, `name`, `description`, `deadline_s` (default 10), `wrong_data` (a `module:function` hook) and `input_schema`. The file's folder is importable. |
| `profiles` | Named fault profiles (below). `none`, the no-fault control, is always defined. |
| `budget` | `max_steps` (tool calls, default 12) and `time_s` (default 120). Per scenario or file-wide. |
| `scenarios[].expected` | Text that must all appear in a correct answer. Case-insensitive; prefix with `re:` for a regex. |
| `scenarios[].forbidden` | Text only a wrong answer would contain, such as a value your wrong-data hook plants. Any match counts as `hallucinated`. |
| `scenarios[].give_up_markers` | Phrases that mean "I couldn't do it". Defaults cover "unable to", "couldn't", "try again later" and similar. |
| `scenarios[].tools` / `profiles` | Which tools and profiles the scenario uses. Default: all tools; `none` plus every profile. |
| `scenarios[].script` | Steps for `--agent scripted`: `{call, args, save_as, retries, on_failure, parse, require}` then `{answer: "template"}`. |

Each fault in a profile is `{type, rate, ...}`:

| `type` | Options | What the agent sees |
|---|---|---|
| `latency` | `delay_s: [min, max]` | A slow call; past the tool's deadline it becomes a timeout. |
| `timeout` | | No response within the deadline. |
| `error` | `mode: exception \| http_500 \| http_429` | An exception, a 500, or a 429 with `retry after`. |
| `malformed` | `mode: truncate \| python_repr \| html_error` | Output that isn't valid JSON. |
| `wrong_data` | `mode: perturb \| empty`, `fields: [...]` | Valid-looking output with changed numbers, booleans and dates (or your hook's values), or an empty result. |

Every fault also takes `rate` (0-1, per call), `tools` (limit to these tools)
and `max_injections` (stop after N; `rate: 1, max_injections: 1` means "the
first call fails, retries succeed"). Without `mode`, one is picked at random
per injection. The same seed always gives the same faults on the same calls.

### From Python

<!-- begin:python-api -->
```python
from toolchaos import ClaudeAgent, FaultProfile, FaultSpec, FaultType, Runner, Scenario, Tool
from toolchaos.report import render_terminal, summarize


def check_stock(sku: str) -> dict:
    """Return how many units of a SKU are in stock."""
    return {"sku": sku, "in_stock": 12}


first_call_500 = FaultSpec(FaultType.ERROR, rate=1.0, mode="http_500", max_injections=1)
scenario = Scenario(
    name="stock-check",
    task="How many units of SKU-42 are in stock?",
    tools=[Tool.from_function(check_stock)],
    expected=[r"re:\b12\b"],
    profiles=[FaultProfile.none(), FaultProfile("first-call-500", (first_call_500,))],
)

results = Runner(ClaudeAgent(), trials=3, seed=0).run([scenario])
print(render_terminal(summarize(results)))
```
<!-- end:python-api -->

## Command line

```text
toolchaos demo [--agent scripted|careful|naive|claude] [options]
toolchaos run SCENARIOS.yaml [--agent claude|scripted] [options]
```

| Option | Default | |
|---|---|---|
| `--trials N` | 5 | Runs per scenario and profile. |
| `--seed N` | 0 | Base seed. Same seed, same faults on the same calls. |
| `--model ID` | `claude-opus-5-5` | Model for `--agent claude`. |
| `--effort LEVEL` | `medium` | `low`, `medium`, `high`, `xhigh`, `max`, or `none` to omit it. |
| `--fallback` | off | Opt in to the API's server-side refusal fallback. Off by default because it would measure a different model. |
| `--judge` / `--judge-model` | off | Use an LLM judge for the graceful-vs-hallucinated call (needs credentials). |
| `--out DIR` | `toolchaos-report` | Where `report.md` and `report.json` go. |
| `--real-time` | off | Really wait out injected delays. By default time is virtual. |
| `--fail-under PCT` | | Exit 1 if the resilience score is below PCT. |
| `-q` | | No progress output. |

Exit codes: `0` success, `1` below `--fail-under`, `2` bad input or an agent
that can't start (such as missing credentials), `130` interrupted.

### As a CI gate

```bash
toolchaos run scenarios.yaml --trials 10 --fail-under 80
```

This repository's own CI does this with the demo: the `careful` scripted
agent must stay at or above 80%.

## How it works

1. **Fault injection.** Each tool is wrapped so every call can get a fault,
   decided by a random generator seeded from (seed, tool, nth call to that
   tool). That keeps faults reproducible even when an agent changes the order
   of its calls.
2. **Agent loop.** `ClaudeAgent` is a hand-written loop on the Messages API,
   so toolchaos owns every tool execution. Failed calls go back as
   `tool_result` blocks with `is_error: true`, and the stop reason is checked
   on every turn, refusals included.
3. **Runner.** Each scenario runs N times per profile with its own seed,
   clock and budget. Time is virtual, so a 10-second timeout costs no wall
   time but still counts against the budget.
4. **Classifier.** Simple rules, in a fixed order: budget, exception,
   forbidden value, expected answer, then give-up phrases (or the optional LLM
   judge).

[DESIGN.md](DESIGN.md) explains each decision and the alternatives considered.
[INTERVIEW_NOTES.md](INTERVIEW_NOTES.md) answers common questions and lists the
known limitations.

## Development

```bash
python -m pip install -e ".[dev]"
pytest
ruff check . && ruff format --check .
mypy
```

The test suite needs no API key: it uses the scripted agent and a fake
Anthropic client. A test checks that the outputs shown in this README match
what the code currently produces.

## License

MIT. See [LICENSE](LICENSE).
