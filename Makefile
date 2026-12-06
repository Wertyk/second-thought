UV_RUN = uv run --locked

.PHONY: check check-fast check-frontend fmt test run dev-fake openapi api-types frontend-build e2e e2e-fake hooks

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

.PHONY: licenses
licenses:
	node scripts/frontend_licenses.mjs

.PHONY: demo demo-check failure-tests
demo:
	@set -eu; \
	if [ ! -d frontend/node_modules ]; then \
		pnpm -C frontend install --offline --frozen-lockfile; \
	fi; \
	if [ ! -f frontend/dist/index.html ] || \
		[ -n "$$(find frontend/src frontend/public frontend/index.html frontend/vite.config.ts \
			frontend/tsconfig.json frontend/package.json frontend/pnpm-lock.yaml \
			frontend/pnpm-workspace.yaml -type f -newer frontend/dist/index.html -print -quit)" ]; then \
		$(MAKE) frontend-build; \
	fi; \
	export SECOND_THOUGHT_DEMO=1 ENGINE=real LLM_MODE=replay REPLAY_MISS=offline \
		EMBED_PROBE=false DEMO_NOW=2026-12-06T09:00:00+03:00 DATA_DIR=var/demo; \
	unset OLLAMA_API_KEY; \
	if [ ! -f "$$DATA_DIR/.seeded" ]; then \
		$(UV_RUN) --offline --no-env-file second-thought seed; \
		touch "$$DATA_DIR/.seeded"; \
	fi; \
	exec $(UV_RUN) --offline --no-env-file uvicorn second_thought.interfaces.http.app:create_app \
		--factory --host 127.0.0.1 --port 8080

demo-check:
	@$(UV_RUN) --offline --no-env-file python -m scripts.demo_check

failure-tests:
	@$(UV_RUN) --offline --no-env-file python -m scripts.failure_tests

e2e:
	E2E_ENGINE=real pnpm -C frontend exec playwright test

e2e-fake:
	E2E_ENGINE=fake pnpm -C frontend exec playwright test

hooks:
	@sh scripts/install-hooks

.PHONY: llm-smoke
llm-smoke:
	$(UV_RUN) second-thought llm-smoke

.PHONY: docker-build docker-run docker-smoke deploy
docker-build:
	docker build -t second-thought .

docker-run:
	docker run --rm -p 8080:8080 second-thought

docker-smoke: docker-build
	$(UV_RUN) --offline --no-env-file python -m tests.docker_smoke

deploy:
	fly deploy --ha=false

.PHONY: eval-run eval-report eval-smoke
eval-run:
	$(UV_RUN) second-thought eval run --suite own --split dev --policies naive,always-verify,second-thought --mode replay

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

.PHONY: eval-rescore-heldout eval-verify-heldout eval-publish-replay
eval-rescore-heldout:
	$(UV_RUN) --offline --no-env-file python -m eval.rescore

eval-verify-heldout:
	$(UV_RUN) --offline --no-env-file second-thought eval run --split heldout --mode replay --verify

eval-publish-replay:
	$(UV_RUN) --offline --no-env-file python -c 'from eval.provenance import capture; capture({}, require_clean=True)'
	$(MAKE) eval-run
	$(MAKE) eval-meme MEME_ARGS='--mode replay --ingestion transcript'
	$(MAKE) eval-meme MEME_ARGS='--mode replay --ingestion oracle'
	$(MAKE) eval-forgeteval FORGETEVAL_ARGS='--mode replay'
	$(MAKE) eval-report
