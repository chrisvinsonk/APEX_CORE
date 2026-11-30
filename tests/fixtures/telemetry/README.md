# Telemetry reference fixtures

These checked-in artifacts are test inputs, not measured race data or a claimed benchmark.

- `laps.json`: three laps in one session/configuration. Laps 12 and 13 are clean; lap 14 is pit-in and must be rejected by comparability rules. Lap and sector times are seconds; `compound` is source-defined.
- `samples.json`: per-lap sample arrays keyed by lap number. `timestamp_utc` values are ISO-8601 UTC (the comparison lap is shifted by one absolute minute to prove elapsed-time normalization). Speed is `speed_kph`, throttle/brake are percent, rpm is source units and `gear` is discrete.
- `expected.json`: exact expected values produced by the deterministic pipeline with the default policies and the calibrated `t1` corner (elapsed-time coordinates 1.0–3.0, configuration `monza-2026-v1`). Delta convention is `comparison - reference`.

`tests/test_telemetry_integration.py` loads these files through the real Pydantic DTOs and the real comparison use case. It also derives partial and empty variants in memory to check gap masking, missing channels, rejection and validation failures. No live provider or LLM is used, and no timing/accuracy claim is made.
