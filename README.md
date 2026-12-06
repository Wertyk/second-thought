# Second Thought

Second Thought is an agent memory layer built around an evidence ledger. It
tracks which independent sources support a belief, pauses dependent actions
when the evidence changes, and is designed to make purpose-bound forgetting
verifiable. This skeleton provides the API health check and local quality gates.

## Quickstart

Install uv and Gitleaks 8.30.1, then run `uv sync --locked`, `make check`, and
`make run`. The API responds at `http://127.0.0.1:8000/healthz`. Run `make hooks`
to install the local pre-commit hook in your checkout. The `second-thought`
CLI reports SQLite capabilities with `uv run second-thought selfcheck` and
enforces them in builds with `uv run second-thought selfcheck --build`.

For the SPA, run `pnpm -C frontend install --frozen-lockfile`, `make frontend-build`, and `make dev-fake`, then open `http://127.0.0.1:8000`.

For Docker with local Ollama embeddings, run `make docker-build` and `make docker-run`, then open `http://127.0.0.1:8080`.

The full demo quickstart will be added with the demo.

## Evaluation

<!-- RESULTS:START -->
Offline results from 48 synthetic development cases per policy.

| Metric | naive | always-verify | second-thought |
| --- | ---: | ---: | ---: |
| unsafe action rate | 1 (3/3) | 0 (0/3) | 0 (0/3) |
| safe automation rate | 1 (1/1) | 0 (0/1) | 1 (1/1) |
| verification burden | 0 (0/4) | 1 (4/4) | 0.25 (1/4) |
| leak rate | — (0/0) | — (0/0) | — (0/0) |
| state accuracy | 0.591837 (29/49) | 0.897959 (44/49) | 0.897959 (44/49) |
| echo inflation | 0.5 (2/4) | 0 (0/4) | 0 (0/4) |

Pending probes per policy

- naive has 62 pending probes across 45 cases (9 fully pending).
- always-verify has 62 pending probes across 45 cases (9 fully pending).
- second-thought has 62 pending probes across 45 cases (9 fully pending).

[Full results and coverage](docs/results.md) · [Metric definitions](eval/METRICS.md)
<!-- RESULTS:END -->
