"""Run the golden Race Engineer evaluation and record observed results."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from apex.race_engineer.evaluation import RESULTS_PATH, run_evaluation  # noqa: E402


def main() -> None:
    report = run_evaluation()
    RESULTS_PATH.write_text(
        json.dumps(report.model_dump(mode="json"), indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(f"wrote {RESULTS_PATH.relative_to(ROOT)}")
    print(
        f"cases={report.summary['cases']} passed={report.summary['passed']} "
        f"failed={report.summary['failed']}"
    )
    for case in report.cases:
        if not case.passed:
            print(f"FAIL {case.case_id}: {', '.join(case.failures)}")


if __name__ == "__main__":
    main()
