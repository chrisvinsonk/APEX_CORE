"""Golden evaluation dataset and deterministic runner (AGENT-005).

The dataset is manually reviewed. The runner executes the real graph against
checked-in evidence and records observed outcomes; it never writes expected
values into the result artifact. No timing, accuracy, token-cost or human
usefulness claim is made here.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from pydantic import Field

from apex.race_engineer.contracts import (
    MODEL_VERSION,
    PROMPT_VERSION,
    AgentRequest,
    AgentResponse,
    EvidenceItem,
    Intent,
    KnowledgeRetrievalPort,
    ResponseStatus,
    StrictAgentModel,
)
from apex.race_engineer.evidence import EvidenceValidator
from apex.race_engineer.graph import AgentRuntime, build_agent_graph, build_initial_state
from apex.race_engineer.synthesis import ResponseSynthesizer
from apex.race_engineer.tools import ToolRegistry

ROOT = Path(__file__).resolve().parents[3]
FIXTURES = ROOT / "tests" / "fixtures" / "race_engineer"
DATASET_PATH = FIXTURES / "golden_dataset.json"
EVIDENCE_PATH = FIXTURES / "evidence_sets.json"
RESULTS_PATH = FIXTURES / "evaluation_results.json"


class ExpectedOutcome(StrictAgentModel):
    intent: Intent
    status: ResponseStatus
    tools: tuple[str, ...] = ()
    numeric_values: dict[str, float] = {}
    citation_ids: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    issue_codes: tuple[str, ...] = ()


class GoldenCase(StrictAgentModel):
    case_id: str = Field(min_length=1, max_length=100)
    category: str = Field(min_length=1, max_length=100)
    question: str = Field(min_length=1, max_length=2000)
    evidence_set: str = Field(min_length=1, max_length=100)
    request: dict[str, str | None] = {}
    knowledge_failure: bool = False
    expected: ExpectedOutcome


class GoldenDataset(StrictAgentModel):
    schema_version: str
    description: str
    cases: tuple[GoldenCase, ...]


class CaseObservation(StrictAgentModel):
    intent: Intent
    status: ResponseStatus
    tools: tuple[str, ...] = ()
    numeric_values: dict[str, float] = {}
    citation_ids: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    issue_codes: tuple[str, ...] = ()


class CaseChecks(StrictAgentModel):
    intent: bool
    status: bool
    tools: bool
    numeric_values: bool
    citations: bool
    warnings: bool
    issue_codes: bool


class CaseResult(StrictAgentModel):
    case_id: str
    category: str
    passed: bool
    checks: CaseChecks
    observed: CaseObservation
    failures: tuple[str, ...] = ()


class EvaluationReport(StrictAgentModel):
    schema_version: str
    dataset_sha256: str
    tool_manifest_version: str
    prompt_version: str
    model_version: str
    summary: dict[str, int]
    cases: tuple[CaseResult, ...]


class _FixtureKnowledgePort:
    def __init__(self, evidence: tuple[EvidenceItem, ...]) -> None:
        self._evidence = evidence

    def retrieve(self, query: str, limit: int) -> tuple[EvidenceItem, ...]:
        del query
        return self._evidence[:limit]


class _FailingKnowledgePort:
    def retrieve(self, query: str, limit: int) -> tuple[EvidenceItem, ...]:
        del query, limit
        raise ConnectionError("fixture knowledge port failure")


def run_evaluation() -> EvaluationReport:
    """Execute every golden case and return observed, reproducible results."""
    raw_dataset = DATASET_PATH.read_bytes()
    dataset = GoldenDataset.model_validate(json.loads(raw_dataset.decode("utf-8")))
    evidence_sets = _load_evidence_sets()
    registry = ToolRegistry()
    results: list[CaseResult] = []

    for case in dataset.cases:
        evidence = evidence_sets.get(case.evidence_set, ())
        knowledge: KnowledgeRetrievalPort = (
            _FailingKnowledgePort()
            if case.knowledge_failure
            else _FixtureKnowledgePort(evidence_sets.get("knowledge", ()))
        )
        runtime = AgentRuntime(
            registry=registry,
            validator=EvidenceValidator(),
            synthesizer=ResponseSynthesizer(),
            knowledge=knowledge,
        )
        graph: Any = build_agent_graph(runtime)
        request = AgentRequest.model_validate(
            {"question": case.question, "thread_id": case.case_id, **case.request}
        )
        state = graph.invoke(
            build_initial_state(request, evidence),
            config={"configurable": {"thread_id": case.case_id}},
        )
        response = state["response"]
        validation = state["validation"]
        observed = _observation(response, state, validation)
        checks = _checks(case.expected, observed)
        failures = tuple(name for name, passed in checks.model_dump().items() if not passed)
        results.append(
            CaseResult(
                case_id=case.case_id,
                category=case.category,
                passed=not failures,
                checks=checks,
                observed=observed,
                failures=failures,
            )
        )

    passed = sum(1 for case in results if case.passed)
    return EvaluationReport(
        schema_version=dataset.schema_version,
        dataset_sha256=hashlib.sha256(raw_dataset).hexdigest(),
        tool_manifest_version=registry.manifest_version(),
        prompt_version=PROMPT_VERSION,
        model_version=MODEL_VERSION,
        summary={"cases": len(results), "passed": passed, "failed": len(results) - passed},
        cases=tuple(results),
    )


def _load_evidence_sets() -> dict[str, tuple[EvidenceItem, ...]]:
    raw = json.loads(EVIDENCE_PATH.read_text(encoding="utf-8"))
    return {
        name: tuple(EvidenceItem.model_validate(item) for item in items)
        for name, items in raw.items()
    }


def _observation(
    response: AgentResponse, state: dict[str, Any], validation: Any
) -> CaseObservation:
    numeric: dict[str, float] = {}
    for item in state.get("evidence", ()):
        for value in item.values:
            if value.value is not None and value.name not in numeric:
                numeric[value.name] = value.value
    tools = tuple(
        dict.fromkeys(call.tool.value for call in state.get("tool_calls", ()))
    )
    return CaseObservation(
        intent=response.intent,
        status=response.status,
        tools=tools,
        numeric_values=dict(sorted(numeric.items())),
        citation_ids=tuple(citation.citation_id for citation in response.citations),
        warnings=tuple(response.warnings),
        issue_codes=tuple(sorted({issue.code.value for issue in validation.issues})),
    )


def _checks(expected: ExpectedOutcome, observed: CaseObservation) -> CaseChecks:
    return CaseChecks(
        intent=observed.intent is expected.intent,
        status=observed.status is expected.status,
        tools=observed.tools == expected.tools,
        numeric_values=all(
            observed.numeric_values.get(name) == value
            for name, value in expected.numeric_values.items()
        ),
        citations=all(
            citation in observed.citation_ids for citation in expected.citation_ids
        ),
        warnings=all(warning in observed.warnings for warning in expected.warnings),
        issue_codes=all(code in observed.issue_codes for code in expected.issue_codes),
    )
