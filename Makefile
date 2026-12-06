UV_RUN = uv run --locked

.PHONY: check check-fast fmt test run dev-fake openapi hooks

check: check-fast test

check-fast:
	$(UV_RUN) ruff format --check
	$(UV_RUN) ruff check
	$(UV_RUN) ty check
	$(UV_RUN) lint-imports

fmt:
	$(UV_RUN) ruff format

test:
	$(UV_RUN) pytest -q

run:
	$(UV_RUN) uvicorn second_thought.interfaces.http.app:create_app --factory

dev-fake:
	ENGINE=fake $(UV_RUN) uvicorn second_thought.interfaces.http.app:create_app --factory

openapi:
	$(UV_RUN) second-thought export-openapi

hooks:
	@set -eu; \
	hooks_dir=$$(git rev-parse --git-path hooks); \
	mkdir -p "$$hooks_dir"; \
	hook="$$hooks_dir/pre-commit"; \
	script="$$(pwd -P)/scripts/pre-commit"; \
	if [ -L "$$hook" ] && [ "$$(readlink "$$hook")" = "$$script" ]; then \
		printf 'Pre-commit hook already installed at %s\n' "$$hook"; \
	elif [ -e "$$hook" ] || [ -L "$$hook" ]; then \
		printf 'An existing hook occupies %s\n' "$$hook" >&2; exit 1; \
	else \
		ln -s "$$script" "$$hook"; \
		printf 'Installed pre-commit hook at %s\n' "$$hook"; \
	fi

.PHONY: llm-smoke
llm-smoke:
	$(UV_RUN) second-thought llm-smoke
