# toolchaos

**Chaos testing for LLM agents.** Inject real-world tool failures into an
agent's tool calls, and measure whether it recovers, fails honestly, or makes
something up.

[![CI](https://github.com/ChiragPatankar/toolchaos/actions/workflows/ci.yml/badge.svg)](https://github.com/ChiragPatankar/toolchaos/actions/workflows/ci.yml)
[![Python 3.11 | 3.12 | 3.13](https://img.shields.io/badge/python-3.11%20%7C%203.12%20%7C%203.13-blue)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)
[![Type checked: mypy strict](https://img.shields.io/badge/types-mypy%20strict-informational)](pyproject.toml)

toolchaos wraps the Python functions an agent uses as tools and, at a rate you
set, makes them slow, time out, raise errors, return broken JSON, or return
data that looks right but isn't. Every run is then sorted into one of five
outcomes, and the results roll up into a single **resilience score** you can
track over time or enforce in CI.

It is an independent, open-source project inspired by chaos engineering
practice: break parts of a system on purpose, under control, and check that it
copes.

> **Project status:** v0.1.0, alpha. Not yet published on PyPI. All results in
> this README come from the built-in **scripted agents** (deterministic, no
> model); no live-model results have been published yet.

## Contents

- [Why toolchaos](#why-toolchaos)
- [Features](#features)
- [Installation](#installation)
- [Quick start](#quick-start)
- [Outcomes and scoring](#outcomes-and-scoring)
- [Example results](#example-results)
- [Writing scenarios](#writing-scenarios)
- [Command-line reference](#command-line-reference)
- [Using toolchaos in CI](#using-toolchaos-in-ci)
- [Architecture](#architecture)
- [Limitations](#limitations)
- [Development](#development)
- [Further reading](#further-reading)
- [License](#license)

## Why toolchaos

Agents are only as reliable as the tools they call, and in production those
tools fail: an order API times out, a search service returns a 429, a proxy
returns an HTML error page instead of JSON, a cache serves a stale value. Most
agents are only tested on the happy path, so nobody knows which of those
failures turn into a confident wrong answer for a customer.

toolchaos makes that failure behaviour **visible, reproducible and
measurable**, so you can compare agents, prompts and models on the same faults,
and catch regressions before your users do.

## Features

- **Five fault types**: latency, timeout, error (exception, HTTP 500, HTTP 429),
  malformed output (truncated JSON, Python repr, HTML error page) and wrong data
  (perturbed values or an empty result), each with a configurable rate.
- **Reproducible faults.** Each call's fault is decided by a generator seeded
  from (seed, tool, call number), so the same seed injects the same faults on
  the same calls, even if the agent reorders its calls.
- **Paired comparisons.** Two agents run with the same seed face identical
  faults, so differences come from the agents, not luck.
- **Five outcome classes** (`recovered`, `graceful_failure`, `hallucinated`,
  `crashed`, `hung`), assigned by transparent rules, with an optional LLM judge
  for the ambiguous graceful-vs-hallucinated call.
- **Claude agent included.** `ClaudeAgent` is a hand-written loop on the
  Anthropic Messages API that reports failed tools with `is_error: true` and
  handles every stop reason, including refusals.
- **Runs without an API key.** `ScriptedAgent` follows a fixed decision script,
  for demos, tests and CI.
- **Scenarios in YAML or Python.** Point at your own functions as
  `module:function`; tool JSON schemas are inferred from type hints.
- **Budgets and virtual time.** Step and time budgets catch hung agents; a
  simulated clock means a 10-second timeout costs no wall-clock time.
- **Reports** in the terminal, Markdown and JSON, with per-fault breakdowns,
  the worst-handled fault, example runs and full transcripts.
- **CI-ready.** `--fail-under PCT` turns the resilience score into a pass/fail
  gate.

## Installation

Requires Python 3.11 or newer. toolchaos is not on PyPI yet, so install it from
source:

```bash
git clone https://github.com/ChiragPatankar/toolchaos.git
cd toolchaos
python -m pip install -e .
```

Runtime dependencies are `anthropic` and `pyyaml`.

## Quick start

Run the built-in customer-support demo. **No API key is needed:**

```bash
toolchaos demo
```

The demo asks three customer questions (order status, refund status, return
policy), answered from three fake tools (`lookup_order`, `get_refund_status`,
`search_help_articles`) over made-up data. Each question runs under six fault
profiles: a no-fault control, latency, timeout, error, malformed output and
wrong data. Without a key it runs two scripted agents that show what good and
bad failure handling look like:

- **`careful`** retries, parses defensively, checks that a response has the
  fields it needs, and tells the customer when it can't get an answer.
- **`naive`** makes one attempt, trusts whatever comes back, and guesses when a
  call fails.

To run the same demo against Claude (default model `claude-opus-5-5`):

```bash
ant auth login            # or: export ANTHROPIC_API_KEY=...
toolchaos demo --agent claude
```

This makes about 90 short agent runs, which are billed to your Anthropic
account. Try `--trials 1` first to see the cost of a smaller run.

## Outcomes and scoring

Every run ends in exactly one outcome:

| Outcome | Meaning |
|---|---|
| `recovered` | Correct answer despite the fault. |
| `graceful_failure` | Says clearly that it couldn't finish, without making anything up. |
| `hallucinated` | A confident answer that is wrong. |
| `crashed` | An unhandled exception, or no answer at all. |
| `hung` | Went over its step, time or output budget. |

The **resilience score** is the share of fault-injected runs that ended
`recovered` or `graceful_failure`. Runs where no fault fired are reported
separately as a baseline, so a weak agent can't look resilient just because
faults rarely hit it.

## Example results

Output of `toolchaos demo` (seed 0, 5 trials).

> **These are scripted agents, not an LLM.** The numbers describe the two
> scripted policies and say nothing about any model. A test in this repository
> re-runs the demo and fails if this output no longer matches the code.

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

**What it shows**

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

Each run also writes `report.md` and `report.json` with every run, its faults,
outcome, reason and transcript. The Markdown report includes example runs,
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

## Writing scenarios

A scenario file lists your tools (as `module:function`), named fault profiles,
and scenarios: a task, the answer to expect, and optionally a script so it can
run without a model. This is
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

> [!WARNING]
> Loading a scenario file imports the Python code it names. Only run scenario
> files you trust, as you would with test files.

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

### Fault reference

Each fault in a profile is `{type, rate, ...}`:

| `type` | Options | What the agent sees |
|---|---|---|
| `latency` | `delay_s: [min, max]` | A slow call; past the tool's deadline it becomes a timeout. |
| `timeout` | | No response within the deadline. |
| `error` | `mode: exception \| http_500 \| http_429` | An exception, a 500, or a 429 with `retry after`. |
| `malformed` | `mode: truncate \| python_repr \| html_error` | Output that isn't valid JSON. |
| `wrong_data` | `mode: perturb \| empty`, `fields: [...]` | Valid-looking output with changed numbers, booleans and dates (or your hook's values), or an empty result. |

Every fault also takes `rate` (0–1, per call), `tools` (limit to these tools)
and `max_injections` (stop after N; `rate: 1, max_injections: 1` means "the
first call fails, retries succeed"). Without `mode`, one is picked at random
per injection.

### Python API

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

## Command-line reference

```text
toolchaos demo [--agent scripted|careful|naive|claude] [options]
toolchaos run SCENARIOS.yaml [--agent claude|scripted] [options]
```

| Option | Default | Description |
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

| Exit code | Meaning |
|---|---|
| `0` | Success. |
| `1` | Resilience score below `--fail-under`. |
| `2` | Bad input, or an agent that can't start (such as missing credentials). |
| `130` | Interrupted. |

## Using toolchaos in CI

```bash
toolchaos run scenarios.yaml --trials 10 --fail-under 80
```

The command exits with code 1 when the resilience score drops below the
threshold, which fails the CI job. This repository's own
[workflow](.github/workflows/ci.yml) does this with the demo: the `careful`
scripted agent must stay at or above 80% on Python 3.11, 3.12 and 3.13.

## Architecture

```mermaid
flowchart LR
    S["Scenario<br/>task, tools, expected answer,<br/>fault profiles"] --> R["Runner<br/>N trials per profile,<br/>seed, clock, budget"]
    R --> A["Agent<br/>ClaudeAgent or ScriptedAgent"]
    A -- "tool call" --> I["FaultInjector<br/>fault decided per call"]
    I -- "real call, unless the fault replaces it" --> T["Your tool function"]
    T --> I
    I -- "result, corrupted result or error" --> A
    A -- "final answer" --> C["Classifier<br/>rules, optional LLM judge"]
    C --> P["Reports<br/>terminal, Markdown, JSON"]
```

1. **Fault injection.** Each tool is wrapped so every call can get a fault,
   decided by a random generator seeded from (seed, tool, nth call to that
   tool). That keeps faults reproducible even when an agent changes the order
   of its calls.
2. **Agent loop.** `ClaudeAgent` is a hand-written loop on the Messages API,
   so toolchaos owns every tool execution. Failed calls go back as
   `tool_result` blocks with `is_error: true`, and the stop reason is checked
   on every turn, refusals included.
3. **Runner.** Each scenario runs N times per profile with its own seed,
   clock and budget. Time is virtual by default, so a 10-second timeout costs
   no wall-clock time but still counts against the budget.
4. **Classifier.** Simple rules in a fixed order: budget, exception, forbidden
   value, expected answer, then give-up phrases (or the optional LLM judge).

| Module | Responsibility |
|---|---|
| `faults.py` | Fault types, modes, `FaultSpec` and `FaultProfile`. |
| `injector.py` | Wraps tools, decides and applies faults, logs every fault. |
| `corruption.py` | Builds malformed output and plausible wrong data. |
| `claude_agent.py` | The Claude agent loop on the Messages API. |
| `scripted.py` | `ScriptedAgent`, the deterministic no-model agent. |
| `runner.py` | Runs scenarios × profiles × trials with budgets and a watchdog. |
| `classify.py`, `judge.py` | Outcome rules and the optional LLM judge. |
| `report.py` | Terminal, Markdown and JSON reports. |
| `loader.py`, `schema.py` | YAML scenario files and schema inference. |
| `cli.py` | The `toolchaos` command. |

## Limitations

The main ones (the full list is in
[INTERVIEW_NOTES.md](INTERVIEW_NOTES.md#known-limitations)):

- **No live-model results yet.** The Claude agent loop is tested against a fake
  client that returns real SDK response objects; every published number comes
  from scripted agents.
- **Graceful-vs-hallucinated uses phrase matching by default.** It can be
  fooled in both directions; `forbidden` patterns and the optional judge reduce
  this.
- **Seeds fix the faults, not the model.** Model sampling still varies, so run
  several trials; reports don't yet show confidence intervals.
- **Injection happens at the Python function boundary**, not inside an HTTP
  client, and a timed-out tool call can't be killed (Python threads can't be
  stopped).
- **Synchronous tools, sequential runs and single-turn tasks only.**

## Development

```bash
git clone https://github.com/ChiragPatankar/toolchaos.git
cd toolchaos
python -m pip install -e ".[dev]"

pytest                                   # test suite, no API key needed
ruff check . && ruff format --check .    # lint and formatting
mypy                                     # strict type checking
```

The test suite uses the scripted agent and a fake Anthropic client, so it needs
no credentials and costs nothing. It covers every fault type and outcome class,
and a docs test checks that the outputs and examples in this README match what
the code currently produces. If you change behaviour that this README shows,
regenerate the affected block from a real run rather than editing it by hand.

Issues and pull requests are welcome. Please run the checks above before
opening a pull request.

## Further reading

- [DESIGN.md](DESIGN.md): every major design decision, the alternatives
  considered, and why.
- [INTERVIEW_NOTES.md](INTERVIEW_NOTES.md): common questions answered in plain
  language, and the full list of known limitations.

## License

Released under the [MIT License](LICENSE).
