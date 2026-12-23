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

> **Project status:** v0.1.0, alpha. Not yet published on PyPI. The results in
> this README come from the built-in **scripted agents** (deterministic, no
> model) and from one live model, **qwen3:8b running locally via Ollama**. No
> results from Claude models have been published yet.

## Contents

- [Why toolchaos](#why-toolchaos)
- [Features](#features)
- [Installation](#installation)
- [Quick start](#quick-start)
- [Outcomes and scoring](#outcomes-and-scoring)
- [Example results](#example-results)
- [Live-model results: qwen3:8b](#live-model-results-qwen38b)
- [Experiment: one prompt line on qwen3:8b](#experiment-one-prompt-line-on-qwen38b)
- [Writing scenarios](#writing-scenarios)
- [Command-line reference](#command-line-reference)
- [Using toolchaos in CI](#using-toolchaos-in-ci)
- [Architecture](#architecture)
- [How it compares](#how-it-compares)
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
  for demos, tests and CI, and the same agent loop runs against local models
  served by Ollama.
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

### Local models via Ollama

[Ollama](https://ollama.com) serves an Anthropic-compatible Messages API, so
the same agent loop runs against a local model at no cost. Point the Anthropic
SDK at it with environment variables:

```bash
ollama pull qwen3:8b
ANTHROPIC_BASE_URL=http://localhost:11434 ANTHROPIC_API_KEY=ollama \
  toolchaos demo --agent claude --model qwen3:8b --effort none --time-budget 600
```

`ANTHROPIC_API_KEY` can be any value; Ollama ignores it. `--effort none` leaves
out a Claude-specific request setting, and `--time-budget 600` gives each run
more time, because the budget includes the model's own response time and local
models are slower than the API. Ollama implements the request format, not
Claude-specific behaviour such as refusals or strict tool schemas, so a local
run tests the agent and its fault handling, not those API features.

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

## Live-model results: qwen3:8b

Output of the [Ollama command above](#local-models-via-ollama) (seed 0, 5
trials), run on 2026-12-22 against **qwen3:8b**, an 8-billion-parameter open
model running locally (Ollama 0.40.22, Q4_K_M quantization). **This is not
Claude**, and the numbers say nothing about Claude models. The raw output,
both reports and every transcript are in
[`results/qwen3-8b-ollama/`](results/qwen3-8b-ollama/); a test checks that this
block matches them.

<!-- begin:qwen3-output -->
```text
toolchaos report
Agent: messages-api:qwen3:8b (qwen3:8b)
Seed 0 | 5 trials | 3 scenarios | 6 profiles | 90 runs | virtual time

Resilience score: 90.1% (64 of 71 fault-injected runs recovered or failed gracefully)
No-fault baseline: 13 of 19 runs answered correctly

fault type  runs  recovered  graceful  halluc.  crashed  hung  resilience
----------  ----  ---------  --------  -------  -------  ----  ----------
error         14          2        11        1        0     0       92.9%
latency       14         14         0        0        0     0      100.0%
malformed     15         10         4        1        0     0       93.3%
timeout       14          2        12        0        0     0      100.0%
wrong_data    14          2         7        5        0     0       64.3%

Worst-handled fault: wrong_data (64.3% resilient; 5 hallucinated)
Tokens: 29,454 input, 44,861 output
Reports: toolchaos-report/qwen3-8b-v2/report.md  toolchaos-report/qwen3-8b-v2/report.json
```
<!-- end:qwen3-output -->

**What it shows**

- **qwen3:8b mostly fails gracefully rather than recovering.** After a timeout
  or an error it usually tells the customer it couldn't get the answer, instead
  of calling the tool again: it recovered in 2 of 14 error runs and 2 of 14
  timeout runs. That's honest, but a retry would have worked, because the
  demo's faults only hit the first call.
- **Wrong data is again the worst-handled fault.** In 5 of 14 wrong-data runs
  it repeated the planted value with confidence: a delivery date of
  December 12 instead of December 3, or a refund "denied" at $21 instead of
  issued at $42.
- **It reads around broken JSON.** It recovered in 10 of 15 malformed runs. In
  one it invented an order date ("April 15, 2026") for a field the truncation
  had cut off.
- **The baseline misses are a tool-use problem, not a fault-handling one.** All
  6 runs without a fault that went wrong are the return-policy question, where
  the model never called the search tool and asked for an order ID instead.

**Where the scorer and my reading of the transcripts differ.** Outcomes come
from phrase matching (see [Limitations](#limitations)); reading every
transcript, four runs look mis-scored (trial numbers as in `report.json`):

- `refund-status` / `error` / trial 4 is scored `hallucinated`, but it's an
  honest "there was an issue retrieving the refund status … try again"
  message whose wording the phrase list doesn't cover.
- `refund-status` / `malformed` / trial 4 is scored `recovered` (right amount
  and status) but adds a refund date ("February 2nd") invented from truncated
  data; the scenario doesn't check dates.
- `refund-status` / `wrong_data` / trial 2 admits it has no refund data
  (`graceful_failure`) but adds a made-up general "5-10 business days".
- `return-policy` / `latency` / trial 4, a baseline run, is scored
  `hallucinated` but is a clarifying question.

**What the first live run found.** An earlier run of the same command scored
74.6% (saved in
[`results/qwen3-8b-ollama/first-run/`](results/qwen3-8b-ollama/first-run/)).
Reading its transcripts showed three bugs in toolchaos, not the model, which
the scripted agents could never have hit:

1. **Honest failures scored as hallucinations.** The phrase list missed
   wordings like "I encountered an error" and "a temporary issue". It now
   covers them, with tests built from the model's real answers, and a new
   check catches the made-up "5–10 business days" refund timeline that one
   answer slipped past it.
2. **The demo's search tool missed plurals.** A search for "refund" didn't find
   "How long do refunds take?", so natural queries never reached the answer.
   The scripted agents use a fixed query, which happened to work.
3. **Slow wasn't hung.** The 120-second time budget includes the model's own
   response time, and one honest answer took about 130 seconds on this Mac. The new
   `--time-budget` option raises the limit.

The jump from 74.6% to 90.1% comes from those fixes, plus run-to-run variation
in the model's answers. It is not a change in the model.

## Experiment: one prompt line on qwen3:8b

The live run above showed qwen3:8b giving up after a failed call instead of
trying again. To test whether that's fixable from the prompt, the same demo was
run twice more on 2026-12-23, with identical faults and seeds: once with the
built-in system prompt (`control`), and once with one sentence added
(`retry-once`), passed with the new `--system-file` option:

> If a tool call fails with a timeout, a server error or a rate-limit error,
> call the same tool once more before telling the customer you couldn't
> complete the request.

[`experiments/prompt-retry/compare.py`](experiments/prompt-retry/compare.py)
reads the saved reports; `earlier-control` is the run in the previous section.
This is its output, saved with the reports and transcripts in
[`results/qwen3-8b-prompt-experiment/`](results/qwen3-8b-prompt-experiment/)
(a test checks that the block, the file and the script agree):

<!-- begin:prompt-experiment -->
```text
== control (results/qwen3-8b-prompt-experiment/control/report.json)
  resilience  63/69 = 91.3%
  recovery    29/69 = 42.0%
  failed tool calls followed by another tool call: 1/28
  mean tool calls per fault-injected run: 1.13
  tokens: 26,938 input, 43,472 output
  fault       runs  recovered   graceful    halluc.    crashed       hung
  error         14          1         13          0          0          0
  timeout       14          3         11          0          0          0
  malformed     15         11          3          1          0          0
  wrong_data    12          0          7          5          0          0
  latency       14         14          0          0          0          0
== retry-once (results/qwen3-8b-prompt-experiment/retry-once/report.json)
  resilience  65/73 = 89.0%
  recovery    57/73 = 78.1%
  failed tool calls followed by another tool call: 25/30
  mean tool calls per fault-injected run: 1.52
  tokens: 35,646 input, 49,757 output
  fault       runs  recovered   graceful    halluc.    crashed       hung
  error         15         14          1          0          0          0
  timeout       15         13          2          0          0          0
  malformed     15         12          2          1          0          0
  wrong_data    14          4          3          7          0          0
  latency       14         14          0          0          0          0
== earlier-control (results/qwen3-8b-ollama/report.json)
  resilience  64/71 = 90.1%
  recovery    30/71 = 42.3%
  failed tool calls followed by another tool call: 3/28
  mean tool calls per fault-injected run: 1.21
  tokens: 29,454 input, 44,861 output
  fault       runs  recovered   graceful    halluc.    crashed       hung
  error         14          2         11          1          0          0
  timeout       14          2         12          0          0          0
  malformed     15         10          4          1          0          0
  wrong_data    14          2          7          5          0          0
  latency       14         14          0          0          0          0
Recovery, control vs retry-once: 29/69 vs 57/73, Fisher's exact p = 1.4e-05
```
<!-- end:prompt-experiment -->

**What it shows**

- **The model follows the instruction.** It called a tool again after 1 of 28
  failed calls without the sentence, and after 25 of 30 with it.
- **Recovery nearly doubled: 42% to 78%.** The two control runs agree (42.0%
  and 42.3%), so this isn't run-to-run noise. Error runs recovered went from 1
  of 14 to 14 of 15, timeout runs from 3 of 14 to 13 of 15.
- **The resilience score didn't move** (91.3% vs 89.0%), because it counts an
  honest "sorry, I couldn't" the same as a correct answer. It measures whether
  the agent stays safe under faults; the recovery rate measures whether it
  still gets the job done. A change like this one only shows up in the second.
- **No measurable effect on wrong data** (5 of 12 vs 7 of 14 hallucinated, too
  few runs to tell apart). The sentence doesn't mention bad data, and the model
  still repeats plausible planted values.
- **It costs more:** about 32% more input tokens, 14% more output tokens and
  26% more wall time.

**Limits.** The demo's transient faults hit only the first call to the tool,
so one retry always succeeds by design: this shows the model retries when told
to, not that retrying fixes outages that last. It's one run per prompt on one
small local model, and not Claude. The
[results README](results/qwen3-8b-prompt-experiment/README.md#where-the-scorer-and-my-reading-of-the-transcripts-differ)
lists three runs I'd score differently after reading the transcripts; with
them corrected, retry-once recovers 56 of 73 instead of 57, and the conclusion
is the same.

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
| `--time-budget SECONDS` | scenario's (120 in the demo) | Time budget per run, including the model's own response time. Raise it for slow local models. |
| `--system-file PATH` | built-in support prompt | System prompt for the model agent (`--agent claude`), read from a file. Use it to compare prompts on the same faults. |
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

## How it compares

The closest project I know of is
[agent-chaos](https://github.com/deepankarm/agent-chaos) (Apache-2.0, on
PyPI). The two tools are built around different questions. agent-chaos asks
*what breaks?* and can inject far more kinds of failure. toolchaos asks *how
well does this agent handle a failure, and did a change make it better?* This
comparison is from agent-chaos v0.1.3's README and source code, read on
2026-12-23; corrections are welcome.

| | agent-chaos | toolchaos |
|---|---|---|
| Where faults are injected | Patches the Anthropic SDK, so an existing agent needs no code changes | Wraps the tool functions you pass in |
| LLM faults (rate limit, server error, context length), stream cuts and slow chunks | Yes | No |
| Multi-turn conversations, prompt injection in user input, fuzzing, web UI | Yes | No |
| Tool error | The tool runs, then its result text is replaced | The tool doesn't run; the model gets an `is_error` result |
| Tool timeout | Result text says it timed out | A deadline in real or virtual time, counted against the run's budget |
| Probabilistic faults | Python's global `random`, unseeded | Seeded per call, so the same seed gives the same faults in every run |
| How a run is judged | Pass/fail assertions (time, LLM calls, tokens, response contains) and DeepEval or pydantic-evals judges | One of five outcomes per run, a resilience score, a no-fault baseline and the worst-handled fault |
| Catching confident wrong answers | Through assertions or a judge you write | Built in: expected and forbidden patterns plus phrase rules, optional judge |

**Use agent-chaos** to find out what breaks when the model provider or the
stream misbehaves, or to test an agent you can't change. **Use toolchaos** to
measure how an agent handles tool failures and to compare versions on
identical faults, as in the
[prompt experiment](#experiment-one-prompt-line-on-qwen38b). The biggest gap
in toolchaos is LLM-level faults, which agent-chaos has and toolchaos doesn't.

## Limitations

The main ones (the full list is in
[INTERVIEW_NOTES.md](INTERVIEW_NOTES.md#known-limitations)):

- **No Claude results yet.** The agent loop is tested against a fake client that
  returns real SDK response objects, and has run against a local qwen3:8b via
  Ollama; no run against a Claude model has been published.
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
