#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
TS="$(date -u +%Y%m%dT%H%M%SZ)"
DEST="${1:-$ROOT/backups/$TS}"
mkdir -p "$DEST/files"

cd "$ROOT"
FILES=()
while IFS= read -r f; do
  FILES+=("$f")
done < <(
  {
    find docs -maxdepth 2 -type f \( -name '*.json' -o -name '*.md' \) | sort
    for f in .env.example docker-compose.yml docker-compose.prodlike.yml Dockerfile.backend Dockerfile.web pyproject.toml README.md; do
      [ -f "$f" ] && echo "$f"
    done
  } | awk '!seen[$0]++'
)

for f in "${FILES[@]}"; do
  mkdir -p "$DEST/files/$(dirname "$f")"
  cp -a "$f" "$DEST/files/$f"
done

python3 - "$DEST/manifest.json" "$TS" "${FILES[@]}" <<'PY'
import json, sys, hashlib, pathlib
manifest_path, ts, *files = sys.argv[1:]
entries = []
for f in files:
    p = pathlib.Path('backups') # unused
    src = pathlib.Path(f)
    data = src.read_bytes()
    entries.append({
        'path': f,
        'sha256': hashlib.sha256(data).hexdigest(),
        'bytes': len(data),
    })
doc = {
    'schema_version': '1.0.0',
    'created_at_utc': ts,
    'root': str(pathlib.Path('.').resolve()),
    'files': entries,
}
pathlib.Path(manifest_path).write_text(json.dumps(doc, indent=2) + '\n', encoding='utf-8')
print(manifest_path)
PY

echo "backup_created=$DEST"
