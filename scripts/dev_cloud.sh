#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
RUN_DIR="/tmp/fidelpdf_local"
MLX_PORT=11434
WEB_PORT=8000
WEB_PID="$RUN_DIR/server.pid"
MLX_PID="$RUN_DIR/mlx.pid"
WEB_LOG="$RUN_DIR/server.log"
CLOUD_ENV="$ROOT_DIR/.env.cloud"
ACTIVE_ENV="$ROOT_DIR/.env"

mkdir -p "$RUN_DIR"

port_pids() {
  lsof -nP -ti ":$1" -sTCP:LISTEN 2>/dev/null || true
}

wait_port() {
  local port="$1" tries=20
  while [ "$tries" -gt 0 ]; do
    if [ -n "$(port_pids "$port")" ]; then
      return 0
    fi
    sleep 0.5
    tries=$((tries - 1))
  done
  return 1
}

stop_port() {
  local name="$1" port="$2" pid_file="$3"
  local pids=""
  if [ -f "$pid_file" ]; then
    pids="$(cat "$pid_file" 2>/dev/null || true)"
    rm -f "$pid_file"
  fi
  pids="$pids $(port_pids "$port")"
  for p in $pids; do
    if [ -n "$p" ] && kill -0 "$p" 2>/dev/null; then
      kill "$p" 2>/dev/null || true
    fi
  done
  sleep 1
  for p in $(port_pids "$port"); do
    kill -9 "$p" 2>/dev/null || true
  done
  if [ -z "$(port_pids "$port")" ]; then
    echo "[$name] stopped (port $port free)"
  else
    echo "[$name] WARN: port $port still listening ($(port_pids "$port"))"
  fi
}

apply_cloud_env() {
  if [ ! -f "$CLOUD_ENV" ]; then
    echo "ERROR: $CLOUD_ENV not found" >&2
    exit 1
  fi
  cp "$CLOUD_ENV" "$ACTIVE_ENV"
  chmod 600 "$ACTIVE_ENV"
  grep -q "^FIDELPDF_MAX_CONCURRENCY=" "$ACTIVE_ENV" || echo "FIDELPDF_MAX_CONCURRENCY=8" >>"$ACTIVE_ENV"
  grep -q "^FIDELPDF_LLM_TIMEOUT=" "$ACTIVE_ENV" || echo "FIDELPDF_LLM_TIMEOUT=90" >>"$ACTIVE_ENV"
  grep -q "^FIDELPDF_TM_PATH=" "$ACTIVE_ENV" || echo "FIDELPDF_TM_PATH=corpus/_cache/tm.sqlite" >>"$ACTIVE_ENV"
  grep -q "^FIDELPDF_CACHE_MODE=" "$ACTIVE_ENV" || echo "FIDELPDF_CACHE_MODE=reuse" >>"$ACTIVE_ENV"
  local model_val base_val
  base_val="$(grep '^FIDELPDF_BASE_URL=' "$ACTIVE_ENV" | cut -d= -f2-)"
  model_val="$(grep '^FIDELPDF_MODEL=' "$ACTIVE_ENV" | cut -d= -f2-)"
  echo "[env] switched to cloud: model=$model_val base=$base_val (tm=corpus/_cache/tm.sqlite, conc=8)"
}

start_cloud() {
  apply_cloud_env
  stop_port "mlx" "$MLX_PORT" "$MLX_PID"
  stop_port "server" "$WEB_PORT" "$WEB_PID"
  (cd "$ROOT_DIR" && nohup "$ROOT_DIR/.venv/bin/fidelpdf" serve --host 127.0.0.1 --port "$WEB_PORT" >"$WEB_LOG" 2>&1 &)
  sleep 1
  wait_port "$WEB_PORT" && echo "[server] started (cloud mode) http://127.0.0.1:$WEB_PORT (log: $WEB_LOG)" || echo "[server] failed to start, check $WEB_LOG"
  echo "$(port_pids "$WEB_PORT" | head -n 1)" >"$WEB_PID"
}

status_all() {
  local base_val mp wp
  base_val="$(grep '^FIDELPDF_BASE_URL=' "$ACTIVE_ENV" 2>/dev/null | cut -d= -f2- || echo 'unknown')"
  mp="$(port_pids "$MLX_PORT" | tr '\n' ' ')"
  wp="$(port_pids "$WEB_PORT" | tr '\n' ' ')"
  echo "[env] active FIDELPDF_BASE_URL=$base_val"
  [ -n "$wp" ] && echo "[server] running  http://127.0.0.1:$WEB_PORT (pid: $wp)" || echo "[server] stopped"
  [ -n "$mp" ] && echo "[mlx] running  http://127.0.0.1:$MLX_PORT (pid: $mp)" || echo "[mlx] stopped"
}

case "${1:-}" in
  start|restart) start_cloud ;;
  stop) stop_port "server" "$WEB_PORT" "$WEB_PID" ;;
  status) status_all ;;
  *) echo "Usage: $0 {start|stop|restart|status}"; exit 1 ;;
esac
