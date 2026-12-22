# qwen3:8b via Ollama: raw results

Unedited output of a real run of the support-bot demo against a local model.
These files are the source for the "Live-model results" section of the main
[README](../../README.md); a test checks that the README matches `output.txt`.

| | |
|---|---|
| Model | `qwen3:8b` (Ollama digest `500a1f067a9f`, 8.2B parameters, Q4_K_M) |
| Server | Ollama 0.40.22, Anthropic-compatible Messages API, on a Mac |
| Date | 2026-12-22, 21:57–22:49 UTC (about 52 minutes) |
| toolchaos | v0.1.0 at the commit that added this folder |
| Command | below |

```bash
ANTHROPIC_BASE_URL=http://localhost:11434 ANTHROPIC_API_KEY=ollama \
  toolchaos demo --agent claude --model qwen3:8b --effort none --time-budget 600 \
  --out toolchaos-report/qwen3-8b-v2
```

Files:

- `output.txt`: the terminal output, exactly as printed. Its last line names
  the folder the reports were first written to; they were then copied here.
- `report.md`, `report.json`: the full reports. `report.json` has every run's
  faults, outcome, reason, final answer and transcript.
- `first-run/`: the first run, before three bugs it exposed were fixed (see the
  main README). Kept so the before-and-after can be checked. It was made by
  the earlier code, which labelled the agent `claude:qwen3:8b` and used a
  120-second time budget.

The model's own sampling is not seeded, so running the command again faces
the same faults on the same calls but gives somewhat different answers.
