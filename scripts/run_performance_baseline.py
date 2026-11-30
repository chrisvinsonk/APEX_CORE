#!/usr/bin/env python3
"""Deterministic local performance baseline for OPS-007.

Runs fixture-backed TestClient workflows and writes docs/performance_baseline.json.
No network, no live providers, no production claims.
"""

from __future__ import annotations

import io
import json
import logging
import os
import platform
import statistics
import sys
import time
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

os.environ.setdefault("LOG_LEVEL", "WARNING")

from fastapi.testclient import TestClient  # noqa: E402
from tests.api_support import build_repository  # noqa: E402
from tests.strategy_support import build_strategy_repository, strategy_scenario  # noqa: E402

from apex.platform.app import create_app  # noqa: E402
from apex.platform.config import reload_settings  # noqa: E402
from apex.platform.dependencies import ApiDependencies  # noqa: E402


def _time_ms(fn, runs: int = 20) -> list[float]:
    samples: list[float] = []
    for _ in range(runs):
        t0 = time.perf_counter()
        fn()
        samples.append((time.perf_counter() - t0) * 1000.0)
    return samples


def _summary(samples: list[float]) -> dict[str, float]:
    ordered = sorted(samples)
    p95 = ordered[max(0, int(len(ordered) * 0.95) - 1)]
    return {
        "runs": float(len(samples)),
        "min_ms": round(min(samples), 3),
        "p50_ms": round(statistics.median(samples), 3),
        "p95_ms": round(p95, 3),
        "max_ms": round(max(samples), 3),
        "avg_ms": round(statistics.mean(samples), 3),
    }


def main() -> int:
    for name in ("httpx", "httpcore", "uvicorn", "uvicorn.error", "uvicorn.access"):
        logging.getLogger(name).setLevel(logging.WARNING)
    buf = io.StringIO()
    with redirect_stdout(buf), redirect_stderr(buf):
        reload_settings()
        repo = build_repository()
        client = TestClient(create_app(ApiDependencies(repository=repo)))

        strategy_repo = build_strategy_repository()
        strategy_client = TestClient(create_app(ApiDependencies(repository=strategy_repo)))

        comparison_body = {
            "session_id": "openf1:session:9001",
            "reference_lap_number": 12,
            "comparison_lap_number": 13,
            "samples": {
                "12": [
                    {
                        "timestamp_utc": f"2026-09-06T14:00:0{i}Z",
                        "source_ref": f"fixture:12:{i}",
                        "speed_kph": 280 + i,
                        "throttle_pct": 100.0,
                        "brake_pct": 0.0,
                        "gear": 8,
                    }
                    for i in range(6)
                ],
                "13": [
                    {
                        "timestamp_utc": f"2026-09-06T14:01:0{i}Z",
                        "source_ref": f"fixture:13:{i}",
                        "speed_kph": 283 + i,
                        "throttle_pct": 100.0,
                        "brake_pct": 0.0,
                        "gear": 8,
                    }
                    for i in range(6)
                ],
            },
        }

        def create_comparison() -> None:
            r = client.post("/api/v1/telemetry/comparisons", json=comparison_body)
            assert r.status_code == 201

        def get_seasons() -> None:
            r = client.get("/api/v1/seasons")
            assert r.status_code == 200

        scenario = strategy_scenario().model_dump(mode="json")

        def strategy_workflow() -> None:
            r = strategy_client.post("/api/v1/strategy/scenarios", json=scenario)
            assert r.status_code == 201
            sid = r.json()["scenario_id"]
            sim = strategy_client.post(
                "/api/v1/strategy/runs",
                json={"scenario_id": sid, "mode": "deterministic"},
            )
            assert sim.status_code == 201

        measurements = {
            "catalog.seasons.get": _summary(_time_ms(get_seasons)),
            "telemetry.comparisons.create": _summary(_time_ms(create_comparison)),
            "strategy.scenario_create_and_run": _summary(_time_ms(strategy_workflow, runs=5)),
        }

    report = {
        "schema_version": "1.0.0",
        "artifact_type": "local_performance_baseline",
        "observed_at_epoch_s": int(time.time()),
        "environment": {
            "python": platform.python_version(),
            "platform": platform.platform(),
            "machine": platform.machine(),
            "processor": platform.processor() or "unknown",
        },
        "dataset": {
            "mode": "fixture_backed_in_memory",
            "notes": "TestClient with deterministic fixtures; no network/provider/production data.",
        },
        "measurements": measurements,
        "slo_candidates": {
            "status": "provisional_local_dev_only",
            "disclaimer": (
                "Candidates are local fixture observations, not production SLO commitments."
            ),
            "candidates": [
                {
                    "name": "catalog_get_p95_ms",
                    "target": 250,
                    "observed": measurements["catalog.seasons.get"]["p95_ms"],
                },
                {
                    "name": "comparison_create_p95_ms",
                    "target": 500,
                    "observed": measurements["telemetry.comparisons.create"]["p95_ms"],
                },
                {
                    "name": "strategy_run_p95_ms",
                    "target": 1500,
                    "observed": measurements["strategy.scenario_create_and_run"]["p95_ms"],
                },
            ],
        },
    }

    out = ROOT / "docs" / "performance_baseline.json"
    out.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(str(out))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
