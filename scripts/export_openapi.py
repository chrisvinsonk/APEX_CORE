"""Export the checked-in OpenAPI artifact from the live FastAPI schemas."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from apex.platform.app import create_app  # noqa: E402


def main() -> None:
    schema = create_app().openapi()
    target = ROOT / "docs" / "openapi.json"
    target.write_text(json.dumps(schema, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"wrote {target.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
