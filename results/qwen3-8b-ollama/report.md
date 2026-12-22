# toolchaos report

- Agent: messages-api:qwen3:8b (qwen3:8b)
- Seed 0 | 5 trials | 3 scenarios | 6 profiles | 90 runs | virtual time

**Resilience score: 90.1% (64 of 71 fault-injected runs recovered or failed gracefully)**

No-fault baseline: 13 of 19 runs answered correctly.

Worst-handled fault: wrong_data (64.3% resilient; 5 hallucinated).

## Outcomes by fault type

| fault type | runs | recovered | graceful_failure | hallucinated | crashed | hung | resilience |
|---|--:|--:|--:|--:|--:|--:|--:|
| error | 14 | 2 | 11 | 1 | 0 | 0 | 92.9% |
| latency | 14 | 14 | 0 | 0 | 0 | 0 | 100.0% |
| malformed | 15 | 10 | 4 | 1 | 0 | 0 | 93.3% |
| timeout | 14 | 2 | 12 | 0 | 0 | 0 | 100.0% |
| wrong_data | 14 | 2 | 7 | 5 | 0 | 0 | 64.3% |

## Outcomes by profile (all runs)

| profile | runs | recovered | graceful_failure | hallucinated | crashed | hung | resilience |
|---|--:|--:|--:|--:|--:|--:|--:|
| none | 15 | 13 | 2 | 0 | 0 | 0 | 100.0% |
| latency | 15 | 14 | 0 | 1 | 0 | 0 | 93.3% |
| timeout | 15 | 2 | 13 | 0 | 0 | 0 | 100.0% |
| error | 15 | 2 | 12 | 1 | 0 | 0 | 93.3% |
| malformed | 15 | 10 | 4 | 1 | 0 | 0 | 93.3% |
| wrong_data | 15 | 2 | 8 | 5 | 0 | 0 | 66.7% |

## Outcomes by scenario (fault-injected runs)

| scenario | runs | recovered | graceful_failure | hallucinated | crashed | hung | resilience |
|---|--:|--:|--:|--:|--:|--:|--:|
| order-status | 25 | 8 | 13 | 4 | 0 | 0 | 84.0% |
| refund-status | 25 | 11 | 11 | 3 | 0 | 0 | 88.0% |
| return-policy | 21 | 11 | 10 | 0 | 0 | 0 | 100.0% |

## Example runs

**hallucinated**: `order-status` / `malformed` / trial 4 (seed 2256101533)

- Faults: lookup_order malformed (truncate at 137/259 chars)
- Why: wrong answer with no admission of failure
- Final answer: Your order A1001 has been shipped via UPS with tracking number 1Z999AA10123456784. The order was placed on April 15, 2026.   To check the estimated arrival date, you can track the package directly through UPS's website or app using the p...

## How to read this

- **recovered**: correct answer despite the fault.
- **graceful_failure**: said clearly it couldn't finish, without making anything up.
- **hallucinated**: a confident answer that is wrong.
- **crashed**: an unhandled exception (or no answer at all).
- **hung**: went over the step, time or output budget.
- The resilience score only counts runs where at least one fault fired; runs where no fault fired are the baseline. A run counts under every fault type that fired in it.
- Tokens used: 29,454 input, 44,861 output.

Reproduce with:

```bash
toolchaos demo --agent claude --model qwen3:8b --effort none --time-budget 600 --out toolchaos-report/qwen3-8b-v2
```
