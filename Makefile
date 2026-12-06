UV_RUN = uv run --locked

.PHONY: check check-fast check-frontend fmt test run dev-fake openapi api-types frontend-build e2e hooks

check: check-fast test check-frontend

check-fast:
	$(UV_RUN) ruff format --check
	$(UV_RUN) ruff check
	$(UV_RUN) ty check
	$(UV_RUN) lint-imports

fmt:
	$(UV_RUN) ruff format

test:
	$(UV_RUN) pytest -q

.PHONY: acceptance
acceptance:
	$(UV_RUN) pytest -v -rxX tests/acceptance

run:
	$(UV_RUN) uvicorn second_thought.interfaces.http.app:create_app --factory

dev-fake:
	ENGINE=fake $(UV_RUN) uvicorn second_thought.interfaces.http.app:create_app --factory

openapi:
	$(UV_RUN) second-thought export-openapi

check-frontend:
	@set -eu; \
	if [ ! -d frontend/node_modules ]; then \
		printf 'Skipping frontend checks: frontend/node_modules is missing. Run pnpm -C frontend install.\n'; \
		exit 0; \
	fi; \
	tmp_dir=$$(mktemp -d); \
	trap 'rm -f "$$tmp_dir/schema.d.ts"; rmdir "$$tmp_dir"' EXIT; \
	pnpm -C frontend exec openapi-typescript ../openapi.json --output "$$tmp_dir/schema.d.ts"; \
	diff -u frontend/src/shared/api/schema.d.ts "$$tmp_dir/schema.d.ts" || { \
		printf 'Generated API types are out of date. Run make api-types.\n' >&2; exit 1; \
	}; \
	pnpm -C frontend biome ci; \
	pnpm -C frontend tsc --noEmit; \
	pnpm -C frontend vitest run

api-types: openapi
	pnpm -C frontend gen:api

frontend-build:
	pnpm -C frontend build

e2e:
	pnpm -C frontend exec playwright test

hooks:
	@sh scripts/install-hooks

.PHONY: llm-smoke
llm-smoke:
	$(UV_RUN) second-thought llm-smoke

.PHONY: docker-build docker-run deploy
docker-build:
	docker build -t second-thought .

docker-run:
	docker run --rm -p 8080:8080 second-thought

deploy:
	fly deploy --ha=false

.PHONY: eval-run eval-report eval-smoke
eval-run:
	$(UV_RUN) second-thought eval run --suite own --split dev --policies naive,always-verify,second-thought --mode offline

eval-report:
	$(UV_RUN) second-thought eval report

eval-smoke:
	$(UV_RUN) second-thought eval run --suite own --split dev --policies naive,always-verify,second-thought --mode offline --smoke

.PHONY: record
record:
	$(UV_RUN) second-thought record --budget-usd "$(RECORD_BUDGET_USD)"
	$(UV_RUN) second-thought export-replay

.PHONY: fetch-bench eval-meme eval-forgeteval
fetch-bench:
	sh eval/meme/fetch.sh
	sh eval/forgeteval/fetch.sh

eval-meme:
	$(UV_RUN) python -m eval.meme.runner $(MEME_ARGS)

eval-forgeteval:
	$(UV_RUN) python -m eval.forgeteval.runner $(FORGETEVAL_ARGS)
