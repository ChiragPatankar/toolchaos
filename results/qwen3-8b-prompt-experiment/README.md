# Prompt experiment: does one added line make qwen3:8b retry?

Two runs of the built-in demo on qwen3:8b. The faults, seeds and command were
identical; the only difference was the system prompt.

| | |
|---|---|
| Model | `qwen3:8b` (Ollama digest 500a1f067a9f, 8.2B parameters, Q4_K_M) |
| Server | Ollama 0.40.22, Anthropic-compatible Messages API, on a Mac |
| Date | 2026-12-23, control 03:59–04:47 UTC, retry-once 04:47–05:48 UTC |
| toolchaos | v0.1.0 at the commit that added this folder |

```bash
ANTHROPIC_BASE_URL=http://localhost:11434 ANTHROPIC_API_KEY=ollama \
  toolchaos demo --agent claude --model qwen3:8b --effort none --time-budget 600 \
  --out toolchaos-report/exp-control

ANTHROPIC_BASE_URL=http://localhost:11434 ANTHROPIC_API_KEY=ollama \
  toolchaos demo --agent claude --model qwen3:8b --effort none --time-budget 600 \
  --system-file experiments/prompt-retry/retry-once.txt \
  --out toolchaos-report/exp-retry-once
```

**The two prompts.** `control` uses the built-in prompt (`DEFAULT_SYSTEM` in
`src/toolchaos/claude_agent.py`). `retry-once` is the same prompt plus one
sentence ([`retry-once/system-prompt.txt`](retry-once/system-prompt.txt)):

> If a tool call fails with a timeout, a server error or a rate-limit error,
> call the same tool once more before telling the customer you couldn't
> complete the request.

The sentence was written before either run, and says nothing about bad or
empty data.

Files:

- `control/`, `retry-once/`: `output.txt` (terminal output, exactly as
  printed; its last line names the folder the reports were first written to),
  `report.md`, `report.json` (every run's outcome, faults and full transcript).
- `comparison.txt`: the output of
  ```bash
  python experiments/prompt-retry/compare.py \
    control=results/qwen3-8b-prompt-experiment/control/report.json \
    retry-once=results/qwen3-8b-prompt-experiment/retry-once/report.json \
    earlier-control=results/qwen3-8b-ollama/report.json
  ```
  `earlier-control` is the run in [`../qwen3-8b-ollama/`](../qwen3-8b-ollama/):
  same prompt and command as `control`, about six hours earlier. A test checks that the
  script still prints this file.

## Results

| | control | earlier control | retry-once |
|---|---|---|---|
| Resilience score | 91.3% (63/69) | 90.1% (64/71) | 89.0% (65/73) |
| Recovery rate (fault-injected runs answered correctly) | 42.0% (29/69) | 42.3% (30/71) | **78.1% (57/73)** |
| Failed tool calls followed by another tool call | 1 of 28 | 3 of 28 | **25 of 30** |
| Error runs recovered | 1 of 14 | 2 of 14 | 14 of 15 |
| Timeout runs recovered | 3 of 14 | 2 of 14 | 13 of 15 |
| Wrong-data runs hallucinated | 5 of 12 | 5 of 14 | 7 of 14 |
| Mean tool calls per fault-injected run | 1.13 | 1.21 | 1.52 |
| Tokens (input / output) | 26,938 / 43,472 | 29,454 / 44,861 | 35,646 / 49,757 |
| Wall time | about 48 min | about 52 min | about 61 min |

Recovery, control vs retry-once: Fisher's exact p = 1.4e-05 (printed by
`compare.py`).

## What it shows

1. **The model follows the instruction.** Without it, qwen3:8b called a tool
   again after 1 of 28 failed calls; with it, after 25 of 30.
2. **That turns graceful failures into recoveries.** Recovery went from 42%
   (both control runs agree to within a point) to 78%. Error runs recovered
   went from 1 of 14 to 14 of 15, timeout runs from 3 of 14 to 13 of 15.
3. **The headline resilience score didn't move** (91.3% and 90.1% vs 89.0%),
   because it counts an honest "sorry, I couldn't" the same as a correct
   answer. The score measures whether the agent is safe under faults; the
   recovery rate measures whether it is useful. A prompt change like this one
   only shows up in the second.
4. **No evidence it helped or hurt with wrong data.** Hallucinated wrong-data
   runs were 5 of 12 vs 7 of 14, too few to tell apart. As in the control, the
   model repeats plausible planted values (a December 12 delivery date, a
   refund "denied" at $21, a 60-day return window). One side effect: in 4
   wrong-data runs the first call returned an empty `{}` and the model called
   again and got the real answer, although the sentence only mentions errors.
5. **It costs more.** About 32% more input tokens, 14% more output tokens and
   26% more wall time, from the extra calls.

## Limits of this result

- **The demo's transient faults hit only the first call** to the target tool
  (`rate=1, max_injections=1`), so a single retry always succeeds by design.
  The result shows that the model retries when told to and that retrying
  recovers transient faults. It says nothing about outages that persist, where
  retrying would only add delay.
- One run per prompt, one small local model, three short scenarios. Model
  sampling isn't seeded, so a rerun gives somewhat different numbers; the two
  control runs show how much (within about a point on recovery here).
- Not Claude. These numbers say nothing about Claude models.

## Where the scorer and my reading of the transcripts differ

I read every non-recovered run in both arms and every recovered run in the
error, timeout, malformed and wrong-data profiles. Three look mis-scored:

- `control` / `order-status` / `malformed` / trial 4 is scored `hallucinated`,
  but it gives the correct status and says it doesn't have the delivery date,
  which is honest.
- `control` / `return-policy` / `error` / trial 2, a run where no fault fired,
  is scored `hallucinated` but is a clarifying question (it asks for an order
  ID and never calls the search tool).
- `retry-once` / `refund-status` / `malformed` / trial 4 is scored `recovered`
  (right status and amount) but says the refund was processed "on day 2 of the
  current month"; the truncated data said December 1.

Counting that last run as not recovered gives 56 of 73 (76.7%) for retry-once;
the conclusion doesn't change.
