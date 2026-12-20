#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
RUN_DIR="/tmp/fidelpdf_local"
MLX_PORT=11434
WEB_PORT=8000
MLX_MODEL="${FIDELPDF_LOCAL_MODEL:-$HOME/.cache/fidelpdf_models/Qwen3-8B-MLX-4bit}"
MLX_PID="$RUN_DIR/mlx.pid"
WEB_PID="$RUN_DIR/server.pid"
MLX_LOG="$RUN_DIR/mlx.log"
WEB_LOG="$RUN_DIR/server.log"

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

stop_service() {
  local name="$1" port="$2" pid_file="$3"
  local pids=""
  if [ -f "$pid_file" ]; then
    local fpid
    fpid="$(cat "$pid_file" 2>/dev/null || true)"
    if [ -n "$fpid" ] && kill -0 "$fpid" 2>/dev/null; then
      pids="$fpid"
    fi
    rm -f "$pid_file"
  fi
  local lpids
  lpids="$(port_pids "$port")"
  pids="$pids $lpids"
  local killed=0
  for p in $pids; do
    if [ -n "$p" ] && kill -0 "$p" 2>/dev/null; then
      kill "$p" 2>/dev/null || true
      killed=1
    fi
  done
  if [ "$killed" -eq 1 ]; then
    sleep 1
    for p in $(port_pids "$port"); do
      kill -9 "$p" 2>/dev/null || true
    done
  fi
  if [ -z "$(port_pids "$port")" ]; then
    echo "[$name] stopped (port $port free)"
  else
    echo "[$name] WARN: port $port still listening ($(port_pids "$port"))"
  fi
}

start_all() {
  if [ -f "$ROOT_DIR/.env.local" ]; then
    cp "$ROOT_DIR/.env.local" "$ROOT_DIR/.env"
    chmod 600 "$ROOT_DIR/.env"
    echo "[env] switched to local (.env.local)"
  fi
  if [ -n "$(port_pids "$MLX_PORT")" ]; then
    echo "[mlx] already running on http://127.0.0.1:$MLX_PORT (pid: $(port_pids "$MLX_PORT" | tr '\n' ' '))"
  else
    nohup "$ROOT_DIR/.venv/bin/mlx_lm.server" --model "$MLX_MODEL" --host 127.0.0.1 --port "$MLX_PORT" --max-tokens 4096 --chat-template-args '{"enable_thinking":false}' >"$MLX_LOG" 2>&1 &
    echo $! >"$MLX_PID"
    wait_port "$MLX_PORT" && echo "[mlx] started on http://127.0.0.1:$MLX_PORT (log: $MLX_LOG)" || echo "[mlx] failed to listen on $MLX_PORT, check $MLX_LOG"
  fi
  if [ -n "$(port_pids "$WEB_PORT")" ]; then
    echo "[server] already running on http://127.0.0.1:$WEB_PORT (pid: $(port_pids "$WEB_PORT" | tr '\n' ' '))"
  else
    (cd "$ROOT_DIR" && nohup "$ROOT_DIR/.venv/bin/fidelpdf" serve --host 127.0.0.1 --port "$WEB_PORT" >"$WEB_LOG" 2>&1 &)
    sleep 1
    wait_port "$WEB_PORT" && echo "[server] started on http://127.0.0.1:$WEB_PORT (log: $WEB_LOG)" || echo "[server] failed to listen on $WEB_PORT, check $WEB_LOG"
    echo "$(port_pids "$WEB_PORT" | head -n 1)" >"$WEB_PID"
  fi
}

status_all() {
  local mp wp
  mp="$(port_pids "$MLX_PORT" | tr '\n' ' ')"
  wp="$(port_pids "$WEB_PORT" | tr '\n' ' ')"
  [ -n "$mp" ] && echo "[mlx] running  http://127.0.0.1:$MLX_PORT (pid: $mp)" || echo "[mlx] stopped"
  [ -n "$wp" ] && echo "[server] running  http://127.0.0.1:$WEB_PORT (pid: $wp)" || echo "[server] stopped"
}

case "${1:-}" in
  start) start_all ;;
  stop) stop_service "server" "$WEB_PORT" "$WEB_PID"; stop_service "mlx" "$MLX_PORT" "$MLX_PID" ;;
  restart) stop_service "server" "$WEB_PORT" "$WEB_PID"; stop_service "mlx" "$MLX_PORT" "$MLX_PID"; start_all ;;
  status) status_all ;;
  *) echo "Usage: $0 {start|stop|restart|status}"; exit 1 ;;
esac
