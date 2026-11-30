"""Application service translating deterministic results into agent evidence.

This is the only boundary that imports both telemetry and knowledge contracts.
It copies observed values into race-engineer evidence DTOs; it never computes a
metric or lets the agent reach into another domain's internals (ADR-001).
"""

from __future__ import annotations

from typing import Any

from langgraph.checkpoint.memory import MemorySaver
from pydantic import BaseModel, ConfigDict, Field

from apex.knowledge.contracts import RetrievalQuery, RetrievalResult
from apex.platform.api.errors import ApiError, ErrorCode
from apex.platform.services.comparisons import ComparisonService
from apex.platform.services.knowledge import KnowledgeApplicationService
from apex.race_engineer.contracts import (
    AgentRequest,
    AgentResponse,
    Citation,
    EvidenceItem,
    EvidenceKind,
    MetricValue,
)
from apex.race_engineer.evidence import EvidenceValidator
from apex.race_engineer.graph import AgentRuntime, build_agent_graph, invoke_agent
from apex.race_engineer.synthesis import ResponseSynthesizer
from apex.race_engineer.tools import ToolRegistry
from apex.telemetry.comparison import ComparisonResult
from apex.telemetry.contracts import Metric


class ExplanationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=1, max_length=2000)
    comparison_id: str | None = Field(default=None, max_length=500)
    knowledge_query: str | None = Field(default=None, max_length=2000)
    thread_id: str = Field(default="default", min_length=1, max_length=200)
    session_id: str | None = Field(default=None, max_length=500)
    driver_id: str | None = Field(default=None, max_length=500)
    channel: str | None = Field(default=None, max_length=100)
    max_tool_calls: int | None = Field(default=None, ge=1, le=12)


class RaceEngineerApplicationService:
    """Run one bounded question through the LangGraph evidence workflow."""

    def __init__(
        self,
        comparisons: ComparisonService,
        knowledge: KnowledgeApplicationService | None,
        *,
        max_tool_calls: int = 6,
    ) -> None:
        self._comparisons = comparisons
        self._knowledge = knowledge
        self._max_tool_calls = max_tool_calls
        self._registry = ToolRegistry()
        self._runtime = AgentRuntime(
            registry=self._registry,
            validator=EvidenceValidator(),
            synthesizer=ResponseSynthesizer(),
            knowledge=_KnowledgeEvidenceAdapter(knowledge) if knowledge else None,
            max_tool_calls=max_tool_calls,
        )
        self._graph: Any = build_agent_graph(self._runtime, checkpointer=MemorySaver())

    @property
    def manifest_version(self) -> str:
        return self._registry.manifest_version()

    def explain(
        self, request: ExplanationRequest, *, correlation_id: str | None = None
    ) -> AgentResponse:
        """Build evidence, invoke the graph and return the typed response."""
        evidence: list[EvidenceItem] = []
        if request.comparison_id is not None:
            result = self._comparisons.get(request.comparison_id)
            if result is None:
                raise ApiError(
                    ErrorCode.NOT_FOUND,
                    "comparison not found",
                    404,
                    {"comparison_id": request.comparison_id},
                )
            evidence.extend(_comparison_evidence(request.comparison_id, result))
        elif request.session_id is not None:
            evidence.append(_missing_quality_evidence(request.session_id))

        if request.knowledge_query is not None:
            if self._knowledge is None:
                evidence.append(
                    EvidenceItem(
                        evidence_id="K-UNAVAILABLE",
                        kind=EvidenceKind.KNOWLEDGE,
                        source_tool="retrieve_engineering_knowledge",
                        subject="knowledge",
                        summary="Knowledge retrieval is not configured.",
                        warnings=("KNOWLEDGE_UNAVAILABLE",),
                        valid=False,
                    )
                )
            else:
                retrieval = self._knowledge.retrieve(
                    RetrievalQuery(text=request.knowledge_query),
                    correlation_id=correlation_id,
                )
                evidence.extend(_retrieval_evidence(retrieval))

        limit = min(
            request.max_tool_calls or self._max_tool_calls,
            self._max_tool_calls,
        )
        agent_request = AgentRequest(
            question=request.question,
            thread_id=request.thread_id,
            request_id=correlation_id or "unknown",
            session_id=request.session_id,
            driver_id=request.driver_id,
            comparison_id=request.comparison_id,
            channel=request.channel,
            knowledge_query=request.knowledge_query,
            max_tool_calls=limit,
        )
        return invoke_agent(self._graph, agent_request, tuple(evidence))


class _KnowledgeEvidenceAdapter:
    """Platform adapter: knowledge DTOs become race-engineer evidence."""

    def __init__(self, service: KnowledgeApplicationService) -> None:
        self._service = service

    def retrieve(self, query: str, limit: int) -> tuple[EvidenceItem, ...]:
        from pydantic import ValidationError

        try:
            result = self._service.retrieve(RetrievalQuery(text=query, limit=limit))
        except ValidationError as exc:
            raise ValueError("invalid knowledge query") from exc
        return _retrieval_evidence(result)


def _comparison_evidence(identifier: str, result: ComparisonResult) -> tuple[EvidenceItem, ...]:
    items: list[EvidenceItem] = []
    delta = result.deltas
    if delta is None:
        items.append(
            EvidenceItem(
                evidence_id=_id(identifier, "no-delta"),
                kind=EvidenceKind.LAP_DELTA,
                source_tool="compare_laps",
                subject=f"lap {result.comparison_lap_number} vs {result.reference_lap_number}",
                summary="Comparison produced no metric envelope.",
                reference=identifier,
                warnings=tuple(result.warnings) or ("NO_METRIC_ENVELOPE",),
                valid=False,
            )
        )
        return tuple(items)

    metrics: list[MetricValue] = []
    lap_metric = _metric("lap_time_delta_s", delta.lap_time_delta_s, identifier)
    if lap_metric is not None:
        metrics.append(lap_metric)
    for name, metric_value in (
        ("speed_delta_kph", delta.speed_delta_kph),
        ("telemetry_coverage_pct", delta.telemetry_coverage_pct),
        ("sample_gap_max_s", delta.sample_gap_max_s),
    ):
        value = _metric(name, metric_value, identifier)
        if value is not None:
            metrics.append(value)
    items.append(
        EvidenceItem(
            evidence_id=_id(identifier, "lap-delta"),
            kind=EvidenceKind.LAP_DELTA,
            source_tool="compare_laps",
            subject=f"lap {result.comparison_lap_number} vs {result.reference_lap_number}",
            summary="Deterministic two-lap comparison.",
            reference=identifier,
            values=tuple(metrics),
            citations=(
                _citation(identifier, "lap-delta", result),
            ),
            warnings=tuple(result.warnings),
        )
    )

    sectors = tuple(
        value
        for name, metric_value in delta.sector_deltas_s.items()
        if (value := _metric(f"{name}_delta_s", metric_value, identifier)) is not None
    )
    if sectors:
        items.append(
            EvidenceItem(
                evidence_id=_id(identifier, "sector-delta"),
                kind=EvidenceKind.SECTOR_DELTA,
                source_tool="get_sector_delta",
                subject="sector deltas",
                summary="Deterministic sector deltas; comparison minus reference.",
                reference=identifier,
                values=sectors,
                citations=(_citation(identifier, "sector-delta", result),),
                warnings=tuple(result.warnings),
            )
        )

    for channel, traces in sorted(result.traces.items()):
        comparison_trace = traces[1]
        coverage = _constant_metric(
            "coverage_pct", comparison_trace.coverage_pct, identifier
        )
        max_gap = _constant_metric(
            "max_source_gap_s", comparison_trace.max_source_gap, identifier
        )
        values = [value for value in (coverage, max_gap) if value is not None]
        items.append(
            EvidenceItem(
                evidence_id=_id(identifier, f"channel-{channel}"),
                kind=EvidenceKind.CHANNEL_TRACE,
                source_tool="get_channel_trace",
                subject=f"channel {channel}",
                summary=f"Observed {channel} trace with explicit validity mask.",
                reference=identifier,
                channel=channel,
                values=tuple(values),
                citations=(_citation(identifier, f"channel-{channel}", result),),
                warnings=tuple(comparison_trace.warnings),
            )
        )

    for corner in result.corners:
        values = [
            value
            for name, metric_value in (
                ("time_delta_s", corner.time_delta_s),
                ("speed_delta_at_exit_kph", corner.speed_delta_at_exit_kph),
                ("exit_speed_kph", corner.exit_speed_kph),
            )
            if (value := _metric(name, metric_value, identifier)) is not None
        ]
        items.append(
            EvidenceItem(
                evidence_id=_id(identifier, f"corner-{corner.corner_id}"),
                kind=EvidenceKind.CORNER_METRIC,
                source_tool="get_corner_metrics",
                subject=corner.corner_id,
                summary=f"Corner metrics from configuration {corner.config_version}.",
                reference=identifier,
                values=tuple(values),
                citations=(_citation(identifier, f"corner-{corner.corner_id}", result),),
                warnings=tuple(corner.warnings),
            )
        )

    items.append(
        EvidenceItem(
            evidence_id=_id(identifier, "quality"),
            kind=EvidenceKind.DATA_QUALITY,
            source_tool="get_data_quality_report",
            subject=f"comparison {identifier}",
            summary="Alignment and coverage observations from the comparison.",
            reference=identifier,
            citations=(_citation(identifier, "quality", result),),
            warnings=tuple(dict.fromkeys((*result.warnings, *result.grid.warnings))),
        )
    )
    return tuple(items)


def _retrieval_evidence(result: RetrievalResult) -> tuple[EvidenceItem, ...]:
    items: list[EvidenceItem] = []
    for hit in result.hits:
        flagged = hit.contains_instruction_like_text
        items.append(
            EvidenceItem(
                evidence_id=f"K-{hit.citation_id}",
                kind=EvidenceKind.KNOWLEDGE,
                source_tool="retrieve_engineering_knowledge",
                subject=hit.section,
                summary=hit.text[:500],
                values=(),
                citations=(
                    Citation(
                        citation_id=hit.citation_id,
                        source_ref=hit.chunk_id,
                        title=hit.title,
                        section=hit.section,
                        url=hit.source_url,
                    ),
                ),
                warnings=tuple(result.warnings),
                valid=not flagged,
                contains_instruction_like_text=flagged,
            )
        )
    return tuple(items)


def _missing_quality_evidence(session_id: str) -> EvidenceItem:
    return EvidenceItem(
        evidence_id=f"Q-{session_id[:60]}",
        kind=EvidenceKind.DATA_QUALITY,
        source_tool="get_data_quality_report",
        subject=session_id,
        summary="No stored quality report was supplied for this session.",
        warnings=("NO_QUALITY_REPORT",),
        valid=False,
    )


def _metric(name: str, metric: Metric | None, source_ref: str) -> MetricValue | None:
    if metric is None:
        return None
    return MetricValue(
        name=name,
        value=metric.value,
        unit=metric.unit,
        method_version=metric.method_version,
        source_refs=(source_ref, *metric.source_refs),
        quality_flags=tuple(flag.value for flag in metric.quality_flags),
    )


def _constant_metric(name: str, value: float | None, source_ref: str) -> MetricValue | None:
    if value is None:
        return None
    return MetricValue(
        name=name,
        value=value,
        unit="percent" if name == "coverage_pct" else "s",
        method_version="1.0.0",
        source_refs=(source_ref,),
    )


def _citation(identifier: str, suffix: str, result: ComparisonResult) -> Citation:
    return Citation(
        citation_id=f"C-{_id(identifier, suffix)[3:]}",
        source_ref=identifier,
        title="APEX deterministic telemetry comparison",
        section=f"lap {result.comparison_lap_number} vs {result.reference_lap_number} / {suffix}",
    )


def _id(identifier: str, suffix: str) -> str:
    return f"E-{identifier[:16]}-{suffix}"[:200]
