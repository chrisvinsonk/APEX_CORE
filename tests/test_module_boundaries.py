"""Enforce ADR-001 import boundaries between domain packages."""

import re
from pathlib import Path

SOURCE_ROOT = Path(__file__).resolve().parents[1] / "src" / "apex"
DOMAINS = ("data_platform", "telemetry", "race_engineer", "strategy_simulator", "knowledge")


def test_domain_packages_do_not_import_other_domain_internals() -> None:
    offenders: list[str] = []
    for domain in DOMAINS:
        package = SOURCE_ROOT / domain
        for path in package.rglob("*.py"):
            text = path.read_text(encoding="utf-8")
            for other in DOMAINS:
                if other == domain:
                    continue
                pattern = rf"^\s*(?:from|import)\s+apex\.{other}(?:\.|\s|$)"
                if re.search(pattern, text, re.MULTILINE):
                    offenders.append(f"{path.relative_to(SOURCE_ROOT)} imports apex.{other}")
    assert offenders == [], (
        "Domain modules must not import each other's internals: " + "; ".join(offenders)
    )


def test_all_expected_domain_packages_exist() -> None:
    for domain in DOMAINS:
        assert (SOURCE_ROOT / domain / "__init__.py").is_file()
