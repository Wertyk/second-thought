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

case "${EMBED_PROBE:-0}:${LLM_MODE:-replay}" in
    1:*|true:*|True:*|*:live)
        ollama serve &
        ollama_pid=$!
        ;;
esac

# Fly's HTTP service reaches this IPv4 listener. Binding to IPv6 would expose it to 6PN.
uvicorn second_thought.interfaces.http.app:create_app --factory \
    --host 0.0.0.0 --port 8080 --workers 1 --no-proxy-headers &
uvicorn_pid=$!

wait "$uvicorn_pid"
