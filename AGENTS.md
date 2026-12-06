# AGENTS.md — rules for coding agents working on Second Thought

Second Thought is an agent memory layer that knows what it knows, what it doesn't, and when to forget:
an evidence ledger with derived beliefs, confidence over independent sources, dependency cascades that pause
actions, and verifiable purpose-bound forgetting. This folder is a self-contained project.

## Hard rules

- Do **not** commit, push, tag, rebase or create branches. A human-supervised orchestrator reviews and commits.
- Never print, log, commit or hard-code secrets. Read keys only from environment variables or a local `.env`
  (gitignored). Test data is synthetic only.
- Nothing in this folder may reference files outside it (code, tests, docs, scripts).
- Keep changes inside the paths your brief allows. Shared files (`pyproject.toml`, `uv.lock`, `Makefile`,
  `frontend/package.json`, `frontend/pnpm-lock.yaml`, `src/second_thought/application/ports/`,
  `src/second_thought/application/dto.py`) change only when the brief says so.
- There is no CI. `make check` is the quality gate and must pass before you finish.

## Architecture (Clean Architecture)

```
src/second_thought/
  domain/          pure Python (stdlib + numpy): entities, value objects, domain services. No I/O, no frameworks.
  application/     use cases + ports (typing.Protocol) + DTOs (pydantic). Orchestrates domain. No SQL, no HTTP.
  infrastructure/  adapters implementing ports: sqlite, crypto, llm (Ollama Cloud), embeddings (local Ollama), sor, baseline.
  interfaces/      delivery: http (FastAPI JSON API + SPA static files) and cli.
  bootstrap.py     composition root wiring adapters into use cases.
frontend/          React + Vite + TypeScript SPA.
```

Dependency rule, enforced by import-linter: `interfaces -> bootstrap -> infrastructure -> application -> domain`.
`domain` must not import pydantic, yaml, sqlite3, httpx, fastapi or cryptography. `interfaces` must not import
`infrastructure` directly. Business rules live in `domain`; orchestration in `application`.

Frontend layers: `routes -> features -> entities -> shared`, imports only downward (Biome `noRestrictedImports`).
API types are generated from the backend OpenAPI schema; never hand-edit `frontend/src/shared/api/schema.d.ts`.

## Runtime facts

- LLM: development uses the local signed-in Ollama daemon with no API key. The default Ollama Cloud model
  `deepseek-v4.1-flash:1017` is requested as `deepseek-v4.1-flash:1017-cloud` through the daemon. The optional
  direct transport uses `https://ollama.com/api/chat` with `Authorization: Bearer $OLLAMA_API_KEY`.
  No structured outputs in the cloud: prompt for JSON, validate with
  Pydantic, one repair retry, then a per-prompt fallback. Modes: `live`, `replay` (committed fixtures), `offline`.
  The LLM only proposes structure and words; every confidence number and decision comes from deterministic code.
  `REPLAY_MISS` selects `offline`, `live` or `error`. `LLM_DAILY_BUDGET_USD` defaults to 0 and
  `LLM_SESSION_CALLS` to 40. The budget counts outbound attempts, including retries and repairs.
- Runtime free-text events use model extraction in live/replay mode, with offline rules as fallback.
  Trusted scenario imports always use deterministic extraction of their text, structured `fields`, and `meta`
  so replaying the seed preserves the S2/S3 goldens.
- Embeddings: **local** Ollama (`/api/embed`, model `nomic-embed-text:v1.5`) or the hashing fallback. Never cloud embeddings.
  Replay uses the versioned embedding cache and falls back to `hash:v1:384` on a miss.
  `EMBED_CACHE_MODEL_ID` pins a replay cache to a different local model digest.
- Time: always from the injected clock (`DEMO_NOW=2026-12-06T09:00:00+03:00` in demo mode); never `datetime.now()` in domain code.

## Tooling (latest versions)

- Python 3.15 via uv. Add dependencies with `uv add <pkg>` (no upper bounds); `uv.lock` pins exact versions.
- ruff (format + lint), ty (strict type checking), import-linter, pytest + hypothesis.
- Frontend: pnpm, Biome, `tsc --noEmit` (strict), Vitest, Playwright for end-to-end tests.
- Use the latest stable versions available at the time of the change; read current package docs rather than
  relying on memory of older APIs.
- Never override package-manager supply-chain policies (pnpm `minimumReleaseAge`, lockfile integrity, build or
  skills approvals). When the newest release is inside the policy window, use the newest release the policy allows.

## Tests

- Every acceptance criterion in your brief has at least one test or a verifiable command.
- Tests exercise behaviour through public interfaces. Do not test mocks; fake only external boundaries
  (cloud LLM via recorded responses or `httpx.MockTransport`, local embeddings via the hashing embedder).
- Property tests (hypothesis) for the invariants named in the design; golden tests for pinned numbers.
- Use synthetic sentinel values when testing that plaintext never leaks.
- Write Playwright specs, but do not launch browsers (`make e2e`, `playwright test`, any `--browser`) inside the
  coding sandbox: macOS blocks them and they crash with system dialogs. Report the specs; the orchestrator runs
  `make e2e` outside the sandbox.

## Finishing a run

Run `make check` and report in your final message: files changed, how each acceptance criterion is verified,
deviations from the brief with reasons, open questions, and suggested follow-ups (not implemented).
