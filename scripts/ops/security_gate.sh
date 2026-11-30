#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT"

echo "== ruff =="
python3 -m ruff check .
echo "== mypy =="
python3 -m mypy src
echo "== pytest =="
python3 -m pytest tests --tb=short -p no:warnings
echo "== openapi =="
python3 scripts/export_openapi.py
git diff --exit-code -- docs/openapi.json
echo "== frontend =="
npm --prefix web run lint
npm --prefix web run typecheck
npm --prefix web test
npm --prefix web run build
echo "== diff check =="
git diff --check

if command -v pip-audit >/dev/null 2>&1; then
  echo "== pip-audit =="
  pip-audit || true
else
  echo "== pip-audit skipped (not installed) =="
fi
if command -v npm >/dev/null 2>&1; then
  echo "== npm audit (report only) =="
  npm --prefix web audit --omit=dev --audit-level=high || true
fi
