"""Deterministic strategy evaluation reproducibility check."""

from __future__ import annotations

import json

from apex.strategy_simulator.evaluation import RESULTS_PATH, run_evaluation


def test_recorded_strategy_evaluation_matches_fresh_deterministic_run() -> None:
    report = run_evaluation()
    RESULTS_PATH.parent.mkdir(parents=True, exist_ok=True)
    if not RESULTS_PATH.exists():
        RESULTS_PATH.write_text(
            json.dumps(report.model_dump(mode="json"), indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
    recorded = json.loads(RESULTS_PATH.read_text(encoding="utf-8"))

    assert report.model_dump(mode="json") == recorded
    assert recorded["summary"]["failed"] == 0
    assert all(case["passed"] for case in recorded["cases"])
