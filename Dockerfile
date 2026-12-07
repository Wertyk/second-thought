FROM node:26.14.0-slim AS frontend
WORKDIR /frontend
RUN npm install --global pnpm@12.26.0
COPY frontend/package.json frontend/pnpm-lock.yaml frontend/pnpm-workspace.yaml ./
RUN pnpm install --frozen-lockfile
COPY frontend/index.html frontend/tsconfig.json frontend/vite.config.ts ./
COPY frontend/src ./src
COPY frontend/public ./public
RUN pnpm build

FROM ollama/ollama:0.40.21 AS ollama
# Ollama 0.40 uses an external CPU llama-server runner and shared libraries.
# Keep versioned libraries and symlinks. GPU backends and llama-quantize stay here.
RUN ls -R /usr/lib/ollama \
    && cd /usr/lib/ollama \
    && mkdir /cpu-ollama \
    && cp -a llama-server libggml.so* libggml-base.so* libggml-cpu*.so* \
        libllama.so* libmtmd.so* *_LICENSE /cpu-ollama/ \
    && for lib in libllama-common.so* libllama-server-impl.so* libggml-blas.so*; do \
        if [ -e "$lib" ]; then cp -a "$lib" /cpu-ollama/; fi; \
    done \
    && ls -l /cpu-ollama

FROM ghcr.io/astral-sh/uv:0.13.13 AS uv

FROM debian:13.8-slim AS runtime-base
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        ca-certificates curl libatomic1 libgomp1 libstdc++6 tini \
    && rm -rf /var/lib/apt/lists/*
COPY --from=ollama /usr/bin/ollama /usr/bin/ollama
COPY --from=ollama /cpu-ollama/ /usr/lib/ollama/
ENV OLLAMA_HOST=http://127.0.0.1:11434 \
    OLLAMA_MODELS=/opt/ollama/models

FROM runtime-base AS models
RUN ollama serve & \
    ollama_pid=$!; \
    trap 'kill "$ollama_pid" 2>/dev/null || true; wait "$ollama_pid" || true' EXIT; \
    timeout 20s curl --noproxy '*' -fs --retry 20 --retry-connrefused --retry-delay 1 \
        --max-time 1 --output /dev/null "$OLLAMA_HOST/api/version" \
    && ollama pull nomic-embed-text:v1.5 \
    && curl --noproxy '*' -fsS --max-time 60 --output /dev/null \
        --json '{"model":"nomic-embed-text:v1.5","input":"Second Thought build check"}' \
        "$OLLAMA_HOST/api/embed"

FROM runtime-base AS runtime
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_PYTHON_PREFERENCE=only-managed \
    UV_PYTHON_INSTALL_DIR=/opt/uv/python \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_NO_CACHE=1 \
    PATH="/opt/venv/bin:${PATH}" \
    PUBLIC_DEMO=true \
    ENGINE=real \
    DATA_DIR=/data \
    EMBED_MODEL=nomic-embed-text:v1.5 \
    EMBED_PROBE=0 \
    LLM_MODE=replay \
    DEMO_NOW=2026-12-06T09:00:00+03:00
WORKDIR /app
COPY pyproject.toml uv.lock .python-version README.md LICENSE ./
COPY src ./src
RUN uv python install 3.15 \
    && uv sync --frozen --no-dev --no-editable \
    && second-thought selfcheck --build \
    && mkdir -p /data
COPY data ./data
COPY eval/results ./eval/results
COPY --from=frontend /frontend/dist ./frontend/dist
COPY --from=models /opt/ollama/models /opt/ollama/models
COPY --chmod=755 docker/entrypoint.sh ./docker/entrypoint.sh
EXPOSE 8080
ENTRYPOINT ["/usr/bin/tini", "-g", "--", "/app/docker/entrypoint.sh"]
