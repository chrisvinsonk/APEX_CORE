"""Golden Race Engineer evaluation reproducibility check (AGENT-005)."""

from __future__ import annotations

import json

from apex.race_engineer.evaluation import RESULTS_PATH, run_evaluation


def test_recorded_evaluation_results_match_fresh_deterministic_run() -> None:
    recorded = json.loads(RESULTS_PATH.read_text(encoding="utf-8"))
    fresh = run_evaluation()

    assert fresh.model_dump(mode="json") == recorded
    assert recorded["summary"] == {"cases": 10, "failed": 0, "passed": 10}
    assert all(case["passed"] for case in recorded["cases"])
