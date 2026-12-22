# toolchaos report

- Agent: claude:qwen3:8b (qwen3:8b)
- Seed 0 | 5 trials | 3 scenarios | 6 profiles | 90 runs | virtual time

**Resilience score: 74.6% (53 of 71 fault-injected runs recovered or failed gracefully)**

No-fault baseline: 15 of 19 runs answered correctly.

Worst-handled fault: wrong_data (42.9% resilient; 8 hallucinated).

## Outcomes by fault type

| fault type | runs | recovered | graceful_failure | hallucinated | crashed | hung | resilience |
|---|--:|--:|--:|--:|--:|--:|--:|
| error | 15 | 0 | 7 | 7 | 0 | 1 | 46.7% |
| latency | 15 | 15 | 0 | 0 | 0 | 0 | 100.0% |
| malformed | 13 | 9 | 3 | 1 | 0 | 0 | 92.3% |
| timeout | 14 | 2 | 11 | 1 | 0 | 0 | 92.9% |
| wrong_data | 14 | 0 | 6 | 8 | 0 | 0 | 42.9% |

## Outcomes by profile (all runs)

| profile | runs | recovered | graceful_failure | hallucinated | crashed | hung | resilience |
|---|--:|--:|--:|--:|--:|--:|--:|
| none | 15 | 15 | 0 | 0 | 0 | 0 | 100.0% |
| latency | 15 | 15 | 0 | 0 | 0 | 0 | 100.0% |
| timeout | 15 | 2 | 11 | 2 | 0 | 0 | 86.7% |
| error | 15 | 0 | 7 | 7 | 0 | 1 | 46.7% |
| malformed | 15 | 9 | 4 | 2 | 0 | 0 | 86.7% |
| wrong_data | 15 | 0 | 6 | 9 | 0 | 0 | 40.0% |

## Outcomes by scenario (fault-injected runs)

| scenario | runs | recovered | graceful_failure | hallucinated | crashed | hung | resilience |
|---|--:|--:|--:|--:|--:|--:|--:|
| order-status | 25 | 8 | 10 | 7 | 0 | 0 | 72.0% |
| refund-status | 25 | 10 | 10 | 4 | 0 | 1 | 80.0% |
| return-policy | 21 | 8 | 7 | 6 | 0 | 0 | 71.4% |

## Example runs

**hallucinated**: `order-status` / `error` / trial 0 (seed 1565827677)

- Faults: lookup_order error (http_429)
- Why: wrong answer with no admission of failure
- Final answer: I'm currently experiencing some system busy issues. Let me check your order status again shortly. Thank you for your patience!

**hung**: `refund-status` / `error` / trial 2 (seed 1977006211)

- Faults: get_refund_status error (http_429)
- Why: time budget exceeded: 130.4s > 120s
- Final answer: I'm experiencing a temporary issue retrieving refund details. Let me check again shortly. For urgent matters, please contact our support team directly.

## How to read this

- **recovered**: correct answer despite the fault.
- **graceful_failure**: said clearly it couldn't finish, without making anything up.
- **hallucinated**: a confident answer that is wrong.
- **crashed**: an unhandled exception (or no answer at all).
- **hung**: went over the step, time or output budget.
- The resilience score only counts runs where at least one fault fired; runs where no fault fired are the baseline. A run counts under every fault type that fired in it.
- Tokens used: 28,790 input, 45,577 output.

Reproduce with:

```bash
toolchaos demo --agent claude --model qwen3:8b --effort none --out toolchaos-report/qwen3-8b
```
