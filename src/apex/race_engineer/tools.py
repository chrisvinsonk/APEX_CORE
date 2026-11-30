"""Typed, read-only analytical tool registry (AGENT-001).

Tools only select and bound previously computed evidence. They never calculate
telemetry values, contact providers or invent missing observations. The registry
validates every call against a typed input schema and enforces an intent-based
allowlist.
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import cast

from pydantic import BaseModel, ConfigDict, Field

from apex.race_engineer.contracts import (
    EvidenceItem,
    EvidenceKind,
    Intent,
    KnowledgeRetrievalPort,
    ToolCall,
    ToolDescriptor,
    ToolName,
    ToolResult,
    ToolStatus,
)

LOG = logging.getLogger("apex.race_engineer.tools")

SUPPORTED_CHANNELS = frozenset(
    {
        "speed_kph",
        "throttle_pct",
        "brake_pct",
        "rpm",
        "distance_m",
        "x",
        "y",
        "z",
        "gear",
        "drs_state",
    }
)


class SessionInput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    session_id: str = Field(min_length=1, max_length=500)


class DriverLapsInput(SessionInput):
    driver_id: str = Field(min_length=1, max_length=500)


class ComparisonInput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    comparison_id: str = Field(min_length=1, max_length=500)


class CornerInput(ComparisonInput):
    corner_id: str | None = Field(default=None, min_length=1, max_length=100)


class ChannelInput(ComparisonInput):
    channel: str = Field(min_length=1, max_length=100)


class KnowledgeInput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    query: str = Field(min_length=1, max_length=2000)
    limit: int = Field(default=5, ge=1, le=20)


@dataclass(frozen=True, slots=True)
class ToolContext:
    evidence: tuple[EvidenceItem, ...] = ()
    knowledge: KnowledgeRetrievalPort | None = None


ToolHandler = Callable[[BaseModel, ToolContext], ToolResult]


@dataclass(frozen=True, slots=True)
class ToolSpec:
    name: ToolName
    description: str
    input_model: type[BaseModel]
    handler: ToolHandler
    evidence_kinds: tuple[EvidenceKind, ...]
    allowed_intents: frozenset[Intent]


_ALL_INTENTS: frozenset[Intent] = frozenset(Intent)


def _intents(*items: Intent) -> frozenset[Intent]:
    return frozenset(items)


def default_tool_specs() -> tuple[ToolSpec, ...]:
    return (
        ToolSpec(
            name=ToolName.GET_SESSION_SUMMARY,
            description="Return stored session-level evidence without deriving new values.",
            input_model=SessionInput,
            handler=_session_summary,
            evidence_kinds=(EvidenceKind.SESSION_SUMMARY,),
            allowed_intents=_ALL_INTENTS,
        ),
        ToolSpec(
            name=ToolName.GET_DRIVER_LAPS,
            description="Return stored driver lap observations for one session.",
            input_model=DriverLapsInput,
            handler=_driver_laps,
            evidence_kinds=(EvidenceKind.DRIVER_LAPS,),
            allowed_intents=_ALL_INTENTS,
        ),
        ToolSpec(
            name=ToolName.COMPARE_LAPS,
            description="Return a deterministic lap comparison evidence bundle.",
            input_model=ComparisonInput,
            handler=_compare_laps,
            evidence_kinds=(
                EvidenceKind.LAP_DELTA,
                EvidenceKind.SECTOR_DELTA,
                EvidenceKind.CHANNEL_TRACE,
                EvidenceKind.CORNER_METRIC,
                EvidenceKind.DATA_QUALITY,
            ),
            allowed_intents=_intents(
                Intent.LAP_COMPARISON,
                Intent.SECTOR_ANALYSIS,
                Intent.CORNER_ANALYSIS,
                Intent.CHANNEL_ANALYSIS,
                Intent.DATA_QUALITY,
            ),
        ),
        ToolSpec(
            name=ToolName.GET_SECTOR_DELTA,
            description="Return sector deltas from a deterministic comparison.",
            input_model=ComparisonInput,
            handler=_sector_delta,
            evidence_kinds=(EvidenceKind.SECTOR_DELTA,),
            allowed_intents=_intents(
                Intent.SECTOR_ANALYSIS, Intent.LAP_COMPARISON, Intent.CORNER_ANALYSIS
            ),
        ),
        ToolSpec(
            name=ToolName.GET_CORNER_METRICS,
            description="Return versioned corner metrics from a deterministic comparison.",
            input_model=CornerInput,
            handler=_corner_metrics,
            evidence_kinds=(EvidenceKind.CORNER_METRIC,),
            allowed_intents=_intents(Intent.CORNER_ANALYSIS, Intent.LAP_COMPARISON),
        ),
        ToolSpec(
            name=ToolName.GET_CHANNEL_TRACE,
            description="Return one observed channel trace or reject unsupported channels.",
            input_model=ChannelInput,
            handler=_channel_trace,
            evidence_kinds=(EvidenceKind.CHANNEL_TRACE,),
            allowed_intents=_intents(Intent.CHANNEL_ANALYSIS, Intent.LAP_COMPARISON),
        ),
        ToolSpec(
            name=ToolName.DETECT_TELEMETRY_ANOMALIES,
            description="Return stored anomaly observations; no diagnosis is inferred.",
            input_model=ComparisonInput,
            handler=_anomalies,
            evidence_kinds=(EvidenceKind.ANOMALY,),
            allowed_intents=_intents(Intent.ANOMALY_DETECTION),
        ),
        ToolSpec(
            name=ToolName.RETRIEVE_ENGINEERING_KNOWLEDGE,
            description="Return sanitized, cited engineering documents through a port.",
            input_model=KnowledgeInput,
            handler=_knowledge,
            evidence_kinds=(EvidenceKind.KNOWLEDGE,),
            allowed_intents=_ALL_INTENTS,
        ),
        ToolSpec(
            name=ToolName.GET_DATA_QUALITY_REPORT,
            description="Return stored coverage, gap and quality observations.",
            input_model=SessionInput,
            handler=_quality,
            evidence_kinds=(EvidenceKind.DATA_QUALITY,),
            allowed_intents=_intents(
                Intent.DATA_QUALITY, Intent.LAP_COMPARISON, Intent.CHANNEL_ANALYSIS
            ),
        ),
    )


class ToolRegistry:
    """Validate, authorize and execute read-only tools through a fixed allowlist."""

    def __init__(self, specs: Sequence[ToolSpec] | None = None) -> None:
        selected = specs if specs is not None else default_tool_specs()
        self._specs = {spec.name: spec for spec in selected}
        if len(self._specs) != len(selected):
            raise ValueError("tool names must be unique")

    def describe(self) -> tuple[ToolDescriptor, ...]:
        return tuple(
            ToolDescriptor(
                name=spec.name,
                description=spec.description,
                input_schema=spec.input_model.model_json_schema(),
                evidence_kinds=spec.evidence_kinds,
            )
            for spec in sorted(self._specs.values(), key=lambda item: item.name.value)
        )

    def manifest_version(self) -> str:
        payload = json.dumps(
            [item.model_dump(mode="json") for item in self.describe()],
            sort_keys=True,
            separators=(",", ":"),
        )
        return hashlib.sha256(payload.encode()).hexdigest()[:12]

    def execute(self, call: ToolCall, context: ToolContext) -> ToolResult:
        spec = self._specs.get(call.tool)
        if spec is None:
            return _failure(call.tool, ToolStatus.NOT_ALLOWED, "UNKNOWN_TOOL")
        if call.intent not in spec.allowed_intents:
            return _failure(call.tool, ToolStatus.NOT_ALLOWED, "INTENT_NOT_ALLOWED")
        try:
            arguments = spec.input_model.model_validate(call.arguments)
        except ValueError:
            fields = sorted(set(call.arguments) - set(spec.input_model.model_fields))
            detail = ",".join(fields) if fields else "payload"
            LOG.warning("tool_arguments_invalid tool=%s fields=%s", call.tool.value, detail)
            return _failure(
                call.tool, ToolStatus.INVALID_ARGUMENTS, f"INVALID_ARGUMENT:{detail}"
            )
        try:
            return spec.handler(arguments, context)
        except Exception as exc:
            LOG.warning(
                "tool_failed tool=%s error=%s", call.tool.value, type(exc).__name__
            )
            return _failure(call.tool, ToolStatus.TOOL_FAILURE, type(exc).__name__)


def _failure(tool: ToolName | str, status: ToolStatus, code: str) -> ToolResult:
    return ToolResult(tool=tool, status=status, warnings=(code,), error_code=code)


def _selected(
    context: ToolContext,
    kinds: tuple[EvidenceKind, ...],
    *,
    reference: str | None = None,
    predicate: Callable[[EvidenceItem], bool] | None = None,
) -> tuple[EvidenceItem, ...]:
    return tuple(
        item
        for item in context.evidence
        if item.kind in kinds
        and (reference is None or item.reference == reference)
        and (predicate is None or predicate(item))
    )[:20]


def _result(tool: ToolName, items: tuple[EvidenceItem, ...]) -> ToolResult:
    if not items:
        return ToolResult(
            tool=tool,
            status=ToolStatus.INSUFFICIENT_EVIDENCE,
            warnings=("NO_EVIDENCE_FROM_TOOL",),
            error_code="NO_EVIDENCE_FROM_TOOL",
        )
    warnings = tuple(
        dict.fromkeys(warning for item in items for warning in item.warnings)
    )
    return ToolResult(tool=tool, status=ToolStatus.OK, evidence=items, warnings=warnings)


def _compare_laps(model: BaseModel, context: ToolContext) -> ToolResult:
    arguments = cast(ComparisonInput, model)
    kinds = (
        EvidenceKind.LAP_DELTA,
        EvidenceKind.SECTOR_DELTA,
        EvidenceKind.CHANNEL_TRACE,
        EvidenceKind.CORNER_METRIC,
        EvidenceKind.DATA_QUALITY,
    )
    selected = _selected(context, kinds, reference=arguments.comparison_id)
    return _result(ToolName.COMPARE_LAPS, selected)


def _session_summary(model: BaseModel, context: ToolContext) -> ToolResult:
    arguments = cast(SessionInput, model)
    return _result(
        ToolName.GET_SESSION_SUMMARY,
        _selected(
            context,
            (EvidenceKind.SESSION_SUMMARY,),
            predicate=lambda item: arguments.session_id in item.citations[0].source_ref
            if item.citations
            else True,
        ),
    )


def _driver_laps(model: BaseModel, context: ToolContext) -> ToolResult:
    arguments = cast(DriverLapsInput, model)
    return _result(
        ToolName.GET_DRIVER_LAPS,
        _selected(
            context,
            (EvidenceKind.DRIVER_LAPS,),
            predicate=lambda item: arguments.driver_id in item.subject
            and arguments.session_id in item.subject,
        ),
    )


def _sector_delta(model: BaseModel, context: ToolContext) -> ToolResult:
    arguments = cast(ComparisonInput, model)
    return _result(
        ToolName.GET_SECTOR_DELTA,
        _selected(
            context,
            (EvidenceKind.SECTOR_DELTA,),
            reference=arguments.comparison_id,
        ),
    )


def _corner_metrics(model: BaseModel, context: ToolContext) -> ToolResult:
    arguments = cast(CornerInput, model)
    return _result(
        ToolName.GET_CORNER_METRICS,
        _selected(
            context,
            (EvidenceKind.CORNER_METRIC,),
            reference=arguments.comparison_id,
            predicate=lambda item: arguments.corner_id is None
            or item.subject == arguments.corner_id,
        ),
    )


def _channel_trace(model: BaseModel, context: ToolContext) -> ToolResult:
    arguments = cast(ChannelInput, model)
    if arguments.channel not in SUPPORTED_CHANNELS:
        return _failure(
            ToolName.GET_CHANNEL_TRACE,
            ToolStatus.INVALID_ARGUMENTS,
            f"UNSUPPORTED_CHANNEL:{arguments.channel}",
        )
    return _result(
        ToolName.GET_CHANNEL_TRACE,
        _selected(
            context,
            (EvidenceKind.CHANNEL_TRACE,),
            reference=arguments.comparison_id,
            predicate=lambda item: item.channel == arguments.channel,
        ),
    )


def _anomalies(model: BaseModel, context: ToolContext) -> ToolResult:
    arguments = cast(ComparisonInput, model)
    return _result(
        ToolName.DETECT_TELEMETRY_ANOMALIES,
        _selected(context, (EvidenceKind.ANOMALY,), reference=arguments.comparison_id),
    )


def _knowledge(model: BaseModel, context: ToolContext) -> ToolResult:
    arguments = cast(KnowledgeInput, model)
    if context.knowledge is None:
        return _failure(
            ToolName.RETRIEVE_ENGINEERING_KNOWLEDGE,
            ToolStatus.TOOL_FAILURE,
            "KNOWLEDGE_UNAVAILABLE",
        )
    items = context.knowledge.retrieve(arguments.query, arguments.limit)
    return _result(ToolName.RETRIEVE_ENGINEERING_KNOWLEDGE, items[: arguments.limit])


def _quality(model: BaseModel, context: ToolContext) -> ToolResult:
    arguments = cast(SessionInput, model)
    return _result(
        ToolName.GET_DATA_QUALITY_REPORT,
        _selected(
            context,
            (EvidenceKind.DATA_QUALITY,),
            predicate=lambda item: not item.citations
            or arguments.session_id in item.citations[0].source_ref,
        ),
    )
