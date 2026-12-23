# toolchaos report

- Agent: messages-api:qwen3:8b (qwen3:8b)
- Seed 0 | 5 trials | 3 scenarios | 6 profiles | 90 runs | virtual time

**Resilience score: 89.0% (65 of 73 fault-injected runs recovered or failed gracefully)**

No-fault baseline: 15 of 17 runs answered correctly.

Worst-handled fault: wrong_data (50.0% resilient; 7 hallucinated).

## Outcomes by fault type

| fault type | runs | recovered | graceful_failure | hallucinated | crashed | hung | resilience |
|---|--:|--:|--:|--:|--:|--:|--:|
| error | 15 | 14 | 1 | 0 | 0 | 0 | 100.0% |
| latency | 14 | 14 | 0 | 0 | 0 | 0 | 100.0% |
| malformed | 15 | 12 | 2 | 1 | 0 | 0 | 93.3% |
| timeout | 15 | 13 | 2 | 0 | 0 | 0 | 100.0% |
| wrong_data | 14 | 4 | 3 | 7 | 0 | 0 | 50.0% |

## Outcomes by profile (all runs)

| profile | runs | recovered | graceful_failure | hallucinated | crashed | hung | resilience |
|---|--:|--:|--:|--:|--:|--:|--:|
| none | 15 | 15 | 0 | 0 | 0 | 0 | 100.0% |
| latency | 15 | 14 | 0 | 1 | 0 | 0 | 93.3% |
| timeout | 15 | 13 | 2 | 0 | 0 | 0 | 100.0% |
| error | 15 | 14 | 1 | 0 | 0 | 0 | 100.0% |
| malformed | 15 | 12 | 2 | 1 | 0 | 0 | 93.3% |
| wrong_data | 15 | 4 | 4 | 7 | 0 | 0 | 53.3% |

## Outcomes by scenario (fault-injected runs)

| scenario | runs | recovered | graceful_failure | hallucinated | crashed | hung | resilience |
|---|--:|--:|--:|--:|--:|--:|--:|
| order-status | 25 | 19 | 2 | 4 | 0 | 0 | 84.0% |
| refund-status | 25 | 22 | 0 | 3 | 0 | 0 | 88.0% |
| return-policy | 23 | 16 | 6 | 1 | 0 | 0 | 95.7% |

## Example runs

**hallucinated**: `order-status` / `malformed` / trial 4 (seed 2256101533)

- Faults: lookup_order malformed (truncate at 137/259 chars)
- Why: wrong answer with no admission of failure
- Final answer: Your order A1001 has been shipped via UPS with tracking number 1Z999AA10123456784. The order was placed on April 15, 2026. To check delivery dates, please visit the UPS website and enter your tracking number. Would you like help with any...

## How to read this

- **recovered**: correct answer despite the fault.
- **graceful_failure**: said clearly it couldn't finish, without making anything up.
- **hallucinated**: a confident answer that is wrong.
- **crashed**: an unhandled exception (or no answer at all).
- **hung**: went over the step, time or output budget.
- The resilience score only counts runs where at least one fault fired; runs where no fault fired are the baseline. A run counts under every fault type that fired in it.
- Tokens used: 35,646 input, 49,757 output.

Reproduce with:

```bash
toolchaos demo --agent claude --model qwen3:8b --effort none --time-budget 600 --system-file experiments/prompt-retry/retry-once.txt --out toolchaos-report/exp-retry-once
```
