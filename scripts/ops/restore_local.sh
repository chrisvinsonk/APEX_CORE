#!/usr/bin/env bash
set -euo pipefail

if [ $# -lt 1 ]; then
  echo "usage: $0 <backup_dir> [--yes]" >&2
  exit 2
fi

BACKUP_DIR="$1"
CONFIRM="${2:-}"
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
MANIFEST="$BACKUP_DIR/manifest.json"

if [ ! -f "$MANIFEST" ]; then
  echo "missing manifest: $MANIFEST" >&2
  exit 1
fi

if [ "$CONFIRM" != "--yes" ]; then
  echo "Refusing restore without --yes. Backup: $BACKUP_DIR" >&2
  exit 3
fi

cd "$ROOT"
python3 - "$MANIFEST" "$BACKUP_DIR" <<'PY'
import json, sys, shutil, pathlib
manifest = json.load(open(sys.argv[1], encoding='utf-8'))
backup_dir = pathlib.Path(sys.argv[2])
for entry in manifest.get('files', []):
    rel = entry['path']
    src = backup_dir / 'files' / rel
    dst = pathlib.Path(rel)
    if not src.exists():
        raise SystemExit(f'missing backup file: {src}')
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)
    print(f'restored {rel}')
PY
