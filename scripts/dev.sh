#!/usr/bin/env bash
set -euo pipefail

# DocuMind AI v2 — Local Development Orchestrator (Apple Silicon M1 8 GB profile)
# Keeps virtual environments, Python caches, PIDs, and logs outside iCloud Desktop.

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BACKEND_DIR="$REPO_ROOT/backend"
FRONTEND_DIR="$REPO_ROOT/frontend"

DATA_HOME="${DOCUMIND_HOME:-$HOME/.local/share/documind-ai}"
VENV_BIN="${DOCUMIND_VENV_BIN:-$DATA_HOME/venvs/backend/bin}"
RUN_DIR="$DATA_HOME/run"
LOG_DIR="$DATA_HOME/logs"
PYCACHE_DIR="${PYTHONPYCACHEPREFIX:-$HOME/.cache/documind/pycache}"

NODE_BIN="${DOCUMIND_NODE_BIN:-}"
if [ -z "$NODE_BIN" ]; then
  if [ -x "$HOME/.nvm/versions/node/v22.23.4/bin/node" ]; then
    NODE_BIN="$HOME/.nvm/versions/node/v22.23.4/bin/node"
  else
    NODE_BIN="$(command -v node)"
  fi
fi

LLAMA_BIN="${DOCUMIND_LLAMA_BIN:-$DATA_HOME/runtime/b13712/llama-b13712/llama-server}"
LLAMA_MODEL="${DOCUMIND_LLAMA_MODEL:-$DATA_HOME/models/Qwen3-4B-Instruct-2507-Q4_K_M.gguf}"
TESSDATA_DIR="${DOCUMIND_OCR_TESSDATA_DIR:-$HOME/.local/share/documind/tessdata}"

mkdir -p "$RUN_DIR" "$LOG_DIR" "$PYCACHE_DIR"

export PYTHONPYCACHEPREFIX="$PYCACHE_DIR"
export HF_HUB_OFFLINE=1
export TRANSFORMERS_OFFLINE=1
export DOCUMIND_OCR_TESSDATA_DIR="$TESSDATA_DIR"

is_running() {
  local name="$1"
  local pid_file="$RUN_DIR/$name.pid"
  [ -f "$pid_file" ] && kill -0 "$(cat "$pid_file")" 2>/dev/null
}

start_proc() {
  local name="$1"
  shift
  if is_running "$name"; then
    echo "$name already running (pid $(cat "$RUN_DIR/$name.pid"))"
    return 0
  fi
  echo "Starting $name..."
  nohup "$@" >"$LOG_DIR/$name.log" 2>&1 < /dev/null &
  echo $! >"$RUN_DIR/$name.pid"
}

stop_proc() {
  local name="$1"
  local pid_file="$RUN_DIR/$name.pid"
  if [ ! -f "$pid_file" ]; then
    return 0
  fi
  local pid
  pid="$(cat "$pid_file")"
  if kill -0 "$pid" 2>/dev/null; then
    echo "Stopping $name (pid $pid)..."
    kill "$pid" 2>/dev/null || true
    for _ in $(seq 1 20); do
      kill -0 "$pid" 2>/dev/null || break
      sleep 0.25
    done
    kill -9 "$pid" 2>/dev/null || true
  fi
  rm -f "$pid_file"
}

check_http() {
  local label="$1"
  local url="$2"
  local code
  code="$(curl -sS -o /dev/null -w "%{http_code}" --max-time 2 "$url" 2>/dev/null || echo "down")"
  echo "  $label: $code ($url)"
}

cmd="${1:-status}"
shift || true

case "$cmd" in
  start)
    echo "Ensuring PostgreSQL is running..."
    docker compose -f "$REPO_ROOT/docker-compose.yml" up -d --wait postgres

    if [ "${DOCUMIND_SKIP_LLAMA:-0}" != "1" ] && [ -x "$LLAMA_BIN" ] && [ -f "$LLAMA_MODEL" ]; then
      start_proc llama \
        "$LLAMA_BIN" \
        -m "$LLAMA_MODEL" \
        --host 127.0.0.1 \
        --port 8089 \
        -c 4096 \
        -np 1 \
        --threads 4 \
        --no-webui
    fi

    (
      cd "$BACKEND_DIR"
      start_proc backend \
        "$VENV_BIN/uvicorn" app.main:app --host 127.0.0.1 --port 8001 --no-server-header
    )

    start_proc frontend \
      "$NODE_BIN" "$FRONTEND_DIR/node_modules/vite/bin/vite.js" \
      "$FRONTEND_DIR" --host 127.0.0.1 --port 5173 --strictPort

    echo "Logs: $LOG_DIR"
    echo "Run '$0 status' to verify readiness."
    ;;

  stop)
    stop_proc embedding-worker
    stop_proc ingestion-worker
    stop_proc frontend
    stop_proc backend
    stop_proc llama
    echo "Application services stopped. PostgreSQL left running (use 'docker compose stop postgres' to stop DB)."
    ;;

  status)
    echo "Services:"
    for name in llama backend frontend ingestion-worker embedding-worker; do
      if is_running "$name"; then
        echo "  $name: running (pid $(cat "$RUN_DIR/$name.pid"))"
      else
        echo "  $name: stopped"
      fi
    done
    echo "Health endpoints:"
    check_http "PostgreSQL/API ready" "http://127.0.0.1:8001/api/v1/ready"
    check_http "API details" "http://127.0.0.1:8001/api/v1/ready/details"
    check_http "llama.cpp" "http://127.0.0.1:8089/health"
    check_http "Frontend" "http://127.0.0.1:5173/"
    ;;

  worker-once)
    # Resource-bounded sequential execution for 8 GB unified RAM:
    # run ingestion first, then embeddings (never both heavy models concurrently).
    echo "Running one ingestion pass..."
    (cd "$BACKEND_DIR" && "$VENV_BIN/python" -m app.workers.cli --once "$@") || true
    echo "Running one embedding pass..."
    (cd "$BACKEND_DIR" && "$VENV_BIN/python" -m app.maintenance.embedding_worker --all-workspaces "$@")
    ;;

  worker-watch)
    echo "Starting background ingestion worker..."
    (cd "$BACKEND_DIR" && start_proc ingestion-worker "$VENV_BIN/python" -m app.workers.cli --continuous --poll-seconds 2)
    echo "Starting background embedding worker..."
    (cd "$BACKEND_DIR" && start_proc embedding-worker "$VENV_BIN/python" -m app.maintenance.embedding_worker --all-workspaces --watch --poll-seconds 3)
    ;;

  *)
    echo "Usage: $0 {start|stop|status|worker-once|worker-watch}" >&2
    exit 2
    ;;
esac
