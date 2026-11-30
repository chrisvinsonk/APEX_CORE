# Strategy Simulator (Stage 4-5)

Deterministic, fixture-backed strategy simulation lives in `src/apex/strategy_simulator/`. No live provider, LLM, Qdrant or accuracy claim is used.

## Boundaries and labels

- Historical laps/pit observations are `observed` inputs supplied as neutral DTOs; the application service translates canonical rows.
- Lap-time, tyre and pit-loss models are `estimated` with explicit assumptions, warnings and method versions.
- Simulation, Monte Carlo and search outputs are `simulated` or `counterfactual`; backtest hindsight baselines are labelled `hindsight` and are not deployable targets.
- Every result carries `schema_version`, model versions, seed/config snapshot hash and warnings.

## Core modules

- `contracts.py`: versioned race-state, event, scenario, result and repository-port contracts.
- `dataset.py`: historical lap dataset builder; excludes out/in/pit/safety-car/outlier/missing laps with reasons.
- `models.py`: transparent baseline lap-time and tyre-degradation estimates (median/MAD, Theil-Sen slopes). Residuals are never treated as pure degradation.
- `pit_loss.py`: `total_loss = stationary_duration + lane_transit_duration`; stationary-only observations cannot be promoted to total loss without explicit assumptions.
- `scenario.py`: scenario validation and bounded deterministic candidate generation; rankings are valid only inside the generated candidate space.
- `simulation.py`: deterministic race-state transitions with explicit event ordering and invariants.
- `monte_carlo.py`: seeded RNG, common random numbers, distributions, pairwise win probability and sensitivity.
- `search.py`: deterministic ranking over generated candidates.
- `backtest.py`: time-cutoff refit, leakage guard, simple baselines, observed remaining-time comparison, hindsight regret labelled as non-deployable.
- `evaluation.py`: deterministic fixture evaluation artifact writer/runner.

## API

Versioned endpoints are exposed through `src/apex/platform/api/strategy.py` and `StrategyApplicationService`:

- `POST /api/v1/strategy/scenarios` create/get scenario snapshots.
- `POST /api/v1/strategy/runs` create deterministic or Monte Carlo run records.
- `GET /api/v1/strategy/runs/{run_id}` fetch persisted run.
- `POST /api/v1/strategy/search` rank candidates in the bounded search space.
- `POST /api/v1/strategy/backtests` run cutoff backtest with leakage guard and baselines.

Errors use the stable `{code,message,details,request_id}` envelope. Strategy stores are injected ports; default in-memory stores are local-development only while ADR-004 remains Proposed.
