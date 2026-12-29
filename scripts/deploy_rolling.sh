#!/usr/bin/env bash
# Single-VPS Zero-Downtime Rolling Upgrade Script (docs/04_DEPLOYMENT_OPS.md §4.1)
# Usage:
#   ./scripts/deploy_rolling.sh api web worker-fast worker-heavy
#   COMPOSE_FILES="-f docker-compose.worker.yml" ./scripts/deploy_rolling.sh worker-fast worker-heavy
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT_DIR"

COMPOSE_FILES="${COMPOSE_FILES:--f docker-compose.control.yml -f docker-compose.worker.yml}"
HEALTH_TIMEOUT_SECONDS="${HEALTH_TIMEOUT_SECONDS:-60}"
DRAIN_WAIT_SECONDS="${DRAIN_WAIT_SECONDS:-70}"

if [[ $# -eq 0 ]]; then
  SERVICES=(api web worker-fast worker-heavy)
else
  SERVICES=("$@")
fi

compose() {
  # shellcheck disable=SC2086
  docker compose $COMPOSE_FILES "$@"
}

wait_for_healthy() {
  local cid="$1"
  local elapsed=0
  local has_hc
  has_hc="$(docker inspect --format '{{if .State.Health}}yes{{else}}no{{end}}' "$cid")"
  if [[ "$has_hc" == "no" ]]; then
    sleep 3
    local running
    running="$(docker inspect --format '{{.State.Running}}' "$cid")"
    [[ "$running" == "true" ]] && return 0
    return 1
  fi
  while (( elapsed < HEALTH_TIMEOUT_SECONDS )); do
    local st
    st="$(docker inspect --format '{{.State.Health.Status}}' "$cid" 2>/dev/null || echo starting)"
    if [[ "$st" == "healthy" ]]; then
      return 0
    fi
    if [[ "$st" == "unhealthy" ]]; then
      echo "[ERROR] New container $cid became unhealthy!" >&2
      docker logs --tail=40 "$cid" >&2 || true
      return 1
    fi
    sleep 2
    elapsed=$((elapsed + 2))
  done
  echo "[ERROR] Timed out waiting for $cid to become healthy (${HEALTH_TIMEOUT_SECONDS}s)" >&2
  return 1
}

roll_service() {
  local svc="$1"
  if [[ "$svc" == "postgres" || "$svc" == "caddy" ]]; then
    echo "[SKIP] Refusing to rolling-restart stateful/edge service '$svc' automatically." >&2
    return 0
  fi

  echo "=== Rolling upgrade: $svc ==="
  mapfile -t OLD_IDS < <(compose ps -q "$svc" | sed '/^$/d')

  if [[ ${#OLD_IDS[@]} -eq 0 ]]; then
    echo "[INFO] No running '$svc' container found; starting fresh."
    compose up -d --no-deps "$svc"
    return 0
  fi

  local target_scale=$(( ${#OLD_IDS[@]} + 1 ))
  compose up -d --no-deps --no-recreate --scale "${svc}=${target_scale}" "$svc"

  mapfile -t ALL_IDS < <(compose ps -q "$svc" | sed '/^$/d')
  local new_id=""
  for cid in "${ALL_IDS[@]}"; do
    local is_old="no"
    for oid in "${OLD_IDS[@]}"; do
      [[ "$cid" == "$oid" ]] && is_old="yes" && break
    done
    if [[ "$is_old" == "no" ]]; then
      new_id="$cid"
      break
    fi
  done

  if [[ -z "$new_id" ]]; then
    echo "[ERROR] Failed to detect new container for '$svc'." >&2
    return 1
  fi

  echo "[INFO] Waiting for new $svc container ($new_id) to pass healthcheck..."
  if ! wait_for_healthy "$new_id"; then
    echo "[ROLLBACK] Removing failed new container $new_id; old container stays live!" >&2
    docker rm -f "$new_id" >/dev/null 2>&1 || true
    return 1
  fi

  echo "[INFO] New $svc ($new_id) is healthy. Gracefully draining old container(s)..."
  for oid in "${OLD_IDS[@]}"; do
    docker kill -s SIGTERM "$oid" >/dev/null 2>&1 || true
  done
  for oid in "${OLD_IDS[@]}"; do
    timeout "$DRAIN_WAIT_SECONDS" docker wait "$oid" >/dev/null 2>&1 || docker stop -t 10 "$oid" >/dev/null 2>&1 || true
    docker rm -f "$oid" >/dev/null 2>&1 || true
  done

  compose up -d --no-deps --no-recreate --scale "${svc}=1" "$svc" >/dev/null 2>&1 || true
  echo "[OK] $svc upgraded with zero downtime."
}

for svc in "${SERVICES[@]}"; do
  roll_service "$svc"
done
echo "=== All target services rolled cleanly ==="
