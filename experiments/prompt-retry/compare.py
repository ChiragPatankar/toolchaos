"""Compare toolchaos report.json files from runs that differ only in the system prompt.

    python experiments/prompt-retry/compare.py LABEL=path/to/report.json ...

Prints, per run: the resilience score, the recovery rate (fault-injected runs
whose answer matched the expected one), outcomes per fault type, and how often a
failed tool call (``is_error``) was followed by another tool call. Standard
library only, so it reads any report.json without toolchaos installed.
"""

from __future__ import annotations

import json
import math
import sys
from collections import Counter
from typing import Any

PROFILES = ("error", "timeout", "malformed", "wrong_data", "latency")
OUTCOMES = ("recovered", "graceful_failure", "hallucinated", "crashed", "hung")
SHORT = {"graceful_failure": "graceful", "hallucinated": "halluc."}


def retried_after_error(record: dict[str, Any]) -> tuple[int, int]:
    """(failed tool results, failed results the model followed with another tool call)."""
    transcript = record["transcript"]
    failed = followed = 0
    for i, message in enumerate(transcript):
        if message["role"] != "user" or not isinstance(message["content"], list):
            continue
        errors = sum(
            1
            for block in message["content"]
            if block.get("type") == "tool_result" and block.get("is_error")
        )
        if not errors:
            continue
        failed += errors
        nxt = transcript[i + 1] if i + 1 < len(transcript) else None
        if (
            nxt
            and nxt["role"] == "assistant"
            and any(block.get("type") == "tool_use" for block in nxt["content"])
        ):
            followed += errors
    return failed, followed


def fisher_two_sided(a: int, b: int, c: int, d: int) -> float:
    """Fisher's exact test on the 2x2 table [[a, b], [c, d]], two-sided."""
    row1, col1, n = a + b, a + c, a + b + c + d

    def prob(x: int) -> float:
        return math.comb(col1, x) * math.comb(n - col1, row1 - x) / math.comb(n, row1)

    observed = prob(a)
    lo, hi = max(0, row1 + col1 - n), min(row1, col1)
    return min(1.0, sum(prob(x) for x in range(lo, hi + 1) if prob(x) <= observed * (1 + 1e-9)))


def summarise(label: str, path: str) -> tuple[int, int]:
    with open(path, encoding="utf-8") as fh:
        records = json.load(fh)["records"]
    faulted = [r for r in records if r["fault_fired"]]
    outcomes = Counter(r["outcome"] for r in faulted)
    good = outcomes["recovered"] + outcomes["graceful_failure"]
    failed = followed = 0
    for r in faulted:
        a, b = retried_after_error(r)
        failed += a
        followed += b
    tokens_in = sum(r["usage"]["input_tokens"] for r in records)
    tokens_out = sum(r["usage"]["output_tokens"] for r in records)
    n = len(faulted)
    print(f"== {label} ({path})")
    print(f"  resilience  {good}/{n} = {good / n:.1%}")
    print(f"  recovery    {outcomes['recovered']}/{n} = {outcomes['recovered'] / n:.1%}")
    print(f"  failed tool calls followed by another tool call: {followed}/{failed}")
    calls = sum(r["tool_calls"] for r in faulted) / n
    print(f"  mean tool calls per fault-injected run: {calls:.2f}")
    print(f"  tokens: {tokens_in:,} input, {tokens_out:,} output")
    print(f"  {'fault':<11}{'runs':>5}" + "".join(f"{SHORT.get(o, o):>11}" for o in OUTCOMES))
    for profile in PROFILES:
        rows = [r for r in faulted if r["profile"] == profile]
        c = Counter(r["outcome"] for r in rows)
        print(f"  {profile:<11}{len(rows):>5}" + "".join(f"{c[o]:>11}" for o in OUTCOMES))
    return outcomes["recovered"], n


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    results = []
    for arg in argv:
        label, _, path = arg.partition("=")
        results.append((label, *summarise(label, path)))
    if len(results) >= 2:
        (l1, r1, n1), (l2, r2, n2) = results[:2]
        p = fisher_two_sided(r1, n1 - r1, r2, n2 - r2)
        print(f"Recovery, {l1} vs {l2}: {r1}/{n1} vs {r2}/{n2}, Fisher's exact p = {p:.2g}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
