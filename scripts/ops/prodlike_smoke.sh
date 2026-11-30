#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT"

COMPOSE="docker compose -f docker-compose.prodlike.yml"
cleanup() { $COMPOSE down -v --remove-orphans >/dev/null 2>&1 || true; }
trap cleanup EXIT

$COMPOSE config -q
$COMPOSE up --build -d
for i in $(seq 1 60); do
  if curl -fsS http://localhost:8080/health/live >/dev/null; then break; fi
  sleep 2
done
curl -fsS http://localhost:8080/health/live
curl -fsS http://localhost:8080/api/v1/seasons >/dev/null
echo "prodlike_smoke=ok"
