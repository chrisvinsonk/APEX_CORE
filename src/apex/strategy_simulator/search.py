"""Deterministic candidate ranking within an explicit candidate space."""

from __future__ import annotations

from apex.strategy_simulator.contracts import (
    STRATEGY_SCHEMA_VERSION,
    CandidateScore,
    ObservationKind,
    SearchResult,
    StrategyScenario,
    stable_hash,
)
from apex.strategy_simulator.scenario import generate_candidates
from apex.strategy_simulator.simulation import (
    SimulationInputs,
    model_versions,
    simulate_candidate,
)


def search_candidates(
    scenario: StrategyScenario, inputs: SimulationInputs
) -> SearchResult:
    """Generate candidates and rank them by deterministic simulated time."""
    candidates, warnings = generate_candidates(scenario)
    scores: list[CandidateScore] = []
    for candidate in candidates:
        run_id = stable_hash(
            {
                "kind": "search",
                "scenario": scenario.snapshot_sha256,
                "candidate": candidate.candidate_id,
            }
        )
        result = simulate_candidate(
            scenario, candidate, inputs, run_id=run_id, trial_index=0
        )
        scores.append(
            CandidateScore(
                candidate=candidate,
                total_time_s=result.total_time_s,
                rank=1,
                warnings=result.warnings,
            )
        )

    scores.sort(key=lambda item: (item.total_time_s, item.candidate.candidate_id))
    ranked = tuple(
        CandidateScore(
            candidate=item.candidate,
            total_time_s=item.total_time_s,
            rank=index,
            warnings=item.warnings,
        )
        for index, item in enumerate(scores, start=1)
    )
    all_warnings = list(warnings)
    all_warnings.extend(inputs.lap_time_model.warnings)
    all_warnings.extend(inputs.tyre_model.warnings)
    all_warnings.extend(inputs.pit_loss.warnings)
    all_warnings.append("NO_CLAIM_OUTSIDE_GENERATED_CANDIDATE_SPACE")
    return SearchResult(
        scenario_id=scenario.scenario_id,
        scenario_snapshot_sha256=scenario.snapshot_sha256,
        seed=scenario.seed,
        candidates_evaluated=len(ranked),
        scores=ranked,
        warnings=tuple(dict.fromkeys(all_warnings)),
        claim_boundary="ranking is valid only inside the generated candidate space",
        model_versions=model_versions(inputs),
        observation_kind=ObservationKind.COUNTERFACTUAL,
        schema_version=STRATEGY_SCHEMA_VERSION,
    )
