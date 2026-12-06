#!/bin/bash
set -euo pipefail

export OLLAMA_HOST=http://127.0.0.1:11434
export OLLAMA_KEEP_ALIVE=-1
export OLLAMA_NUM_PARALLEL=1
export OLLAMA_MAX_LOADED_MODELS=1
export OLLAMA_CONTEXT_LENGTH=2048
export OLLAMA_NO_CLOUD=1

ollama_pid=
uvicorn_pid=
stop_children() {
    local pid
    for pid in "$ollama_pid" "$uvicorn_pid"; do
        if [[ -n "$pid" ]]; then
            kill -TERM "$pid" 2>/dev/null || true
        fi
    done
    wait || true
}
trap stop_children EXIT
trap 'exit 0' TERM INT

ollama serve &
ollama_pid=$!
if ! timeout 20s curl --noproxy '*' -fs --retry 20 --retry-connrefused --retry-delay 1 \
    --max-time 1 --output /dev/null "$OLLAMA_HOST/api/version"; then
    echo "Ollama did not become ready within 20 seconds." >&2
    exit 1
fi

# Empty input loads the model. The API startup probe checks a real vector.
if ! curl --noproxy '*' -fs --max-time 8 --output /dev/null \
    --variable '%EMBED_MODEL' --expand-json '{"model":{{EMBED_MODEL:json}},"input":""}' \
    "$OLLAMA_HOST/api/embed"; then
    echo "Ollama model warmup failed; starting the API." >&2
fi

uvicorn second_thought.interfaces.http.app:create_app --factory \
    --host 0.0.0.0 --port 8080 --workers 1 --proxy-headers &
uvicorn_pid=$!

if kill -0 "$ollama_pid" 2>/dev/null && kill -0 "$uvicorn_pid" 2>/dev/null; then
    wait -n "$ollama_pid" "$uvicorn_pid" || true
fi
echo "Ollama or uvicorn exited." >&2
exit 1
