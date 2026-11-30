"""Versioned contracts for deterministic race-engineer assistance.

The module owns its DTOs so it never imports telemetry or knowledge internals.
Every number arrives as evidence from a deterministic tool; the agent may only
select, qualify or refuse that evidence. No model output is a calculation.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field

TOOL_MANIFEST_VERSION = "1.0.0"
PROMPT_VERSION = "race-engineer-v1.0.0"
MODEL_VERSION = "deterministic-evidence-v1.0.0"


class StrictAgentModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Intent(StrEnum):
    LAP_COMPARISON = "lap_comparison"
    SECTOR_ANALYSIS = "sector_analysis"
    CORNER_ANALYSIS = "corner_analysis"
    CHANNEL_ANALYSIS = "channel_analysis"
    ANOMALY_DETECTION = "anomaly_detection"
    DATA_QUALITY = "data_quality"
    KNOWLEDGE_EXPLANATION = "knowledge_explanation"
    CLARIFICATION = "clarification"
    UNSUPPORTED = "unsupported"


class EvidenceKind(StrEnum):
    SESSION_SUMMARY = "session_summary"
    DRIVER_LAPS = "driver_laps"
    LAP_DELTA = "lap_delta"
    SECTOR_DELTA = "sector_delta"
    CHANNEL_TRACE = "channel_trace"
    CORNER_METRIC = "corner_metric"
    ANOMALY = "anomaly"
    DATA_QUALITY = "data_quality"
    KNOWLEDGE = "knowledge"


class ToolName(StrEnum):
    GET_SESSION_SUMMARY = "get_session_summary"
    GET_DRIVER_LAPS = "get_driver_laps"
    COMPARE_LAPS = "compare_laps"
    GET_SECTOR_DELTA = "get_sector_delta"
    GET_CORNER_METRICS = "get_corner_metrics"
    GET_CHANNEL_TRACE = "get_channel_trace"
    DETECT_TELEMETRY_ANOMALIES = "detect_telemetry_anomalies"
    RETRIEVE_ENGINEERING_KNOWLEDGE = "retrieve_engineering_knowledge"
    GET_DATA_QUALITY_REPORT = "get_data_quality_report"


class ToolStatus(StrEnum):
    OK = "ok"
    INVALID_ARGUMENTS = "invalid_arguments"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"
    NOT_ALLOWED = "not_allowed"
    TOOL_FAILURE = "tool_failure"


class ResponseStatus(StrEnum):
    ANSWERED = "answered"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"
    CLARIFICATION_REQUIRED = "clarification_required"
    REJECTED = "rejected"


class ValidationStatus(StrEnum):
    PASS = "pass"
    QUALIFIED = "qualified"
    FAIL = "fail"


class ClaimStatus(StrEnum):
    SUPPORTED = "supported"
    QUALIFIED = "qualified"
    UNSUPPORTED = "unsupported"


class IssueCode(StrEnum):
    NO_EVIDENCE = "NO_EVIDENCE"
    DUPLICATE_EVIDENCE_ID = "DUPLICATE_EVIDENCE_ID"
    DUPLICATE_CITATION = "DUPLICATE_CITATION"
    MISSING_EVIDENCE_REF = "MISSING_EVIDENCE_REF"
    UNKNOWN_EVIDENCE_REF = "UNKNOWN_EVIDENCE_REF"
    MISSING_CITATION = "MISSING_CITATION"
    UNKNOWN_CITATION = "UNKNOWN_CITATION"
    NULL_NUMERIC_VALUE = "NULL_NUMERIC_VALUE"
    UNSUPPORTED_CHANNEL = "UNSUPPORTED_CHANNEL"
    INSTRUCTION_LIKE_TEXT = "INSTRUCTION_LIKE_TEXT"
    INVALID_EVIDENCE = "INVALID_EVIDENCE"


class Citation(StrictAgentModel):
    citation_id: str = Field(min_length=1, max_length=200)
    source_ref: str = Field(min_length=1, max_length=500)
    title: str = Field(min_length=1, max_length=300)
    section: str = Field(min_length=1, max_length=200)
    url: str | None = None


class MetricValue(StrictAgentModel):
    name: str = Field(min_length=1, max_length=100)
    value: float | None = None
    unit: str = Field(min_length=1, max_length=40)
    method_version: str = Field(min_length=1, max_length=40)
    source_refs: tuple[str, ...] = ()
    quality_flags: tuple[str, ...] = ()


class EvidenceItem(StrictAgentModel):
    evidence_id: str = Field(min_length=1, max_length=200)
    kind: EvidenceKind
    source_tool: str = Field(min_length=1, max_length=100)
    subject: str = Field(min_length=1, max_length=300)
    summary: str = Field(max_length=2000)
    reference: str | None = Field(default=None, max_length=500)
    values: tuple[MetricValue, ...] = ()
    citations: tuple[Citation, ...] = ()
    warnings: tuple[str, ...] = ()
    channel: str | None = None
    valid: bool = True
    contains_instruction_like_text: bool = False


class ToolCall(StrictAgentModel):
    call_id: str = Field(min_length=1, max_length=100)
    tool: ToolName
    arguments: dict[str, str | int | float | bool | None] = {}
    intent: Intent


class ToolResult(StrictAgentModel):
    tool: str = Field(min_length=1, max_length=100)
    status: ToolStatus
    evidence: tuple[EvidenceItem, ...] = ()
    warnings: tuple[str, ...] = ()
    error_code: str | None = None


class Issue(StrictAgentModel):
    code: IssueCode
    message: str = Field(max_length=300)
    evidence_id: str | None = None


class ValidationReport(StrictAgentModel):
    status: ValidationStatus
    issues: tuple[Issue, ...] = ()
    warnings: tuple[str, ...] = ()


class Claim(StrictAgentModel):
    text: str = Field(min_length=1, max_length=1000)
    evidence_ids: tuple[str, ...]
    citation_ids: tuple[str, ...] = ()
    status: ClaimStatus = ClaimStatus.SUPPORTED


class AgentResponse(StrictAgentModel):
    status: ResponseStatus
    answer: str = Field(max_length=4000)
    claims: tuple[Claim, ...] = ()
    citations: tuple[Citation, ...] = ()
    warnings: tuple[str, ...] = ()
    intent: Intent
    question: str = Field(max_length=2000)
    prompt_version: str = PROMPT_VERSION
    model_version: str = MODEL_VERSION
    tool_manifest_version: str = TOOL_MANIFEST_VERSION


class ToolDescriptor(StrictAgentModel):
    name: ToolName
    description: str
    input_schema: dict[str, object]
    evidence_kinds: tuple[EvidenceKind, ...]


class AgentRequest(StrictAgentModel):
    question: str = Field(min_length=1, max_length=2000)
    thread_id: str = Field(default="default", min_length=1, max_length=200)
    request_id: str = Field(default="unknown", min_length=1, max_length=200)
    session_id: str | None = Field(default=None, max_length=500)
    driver_id: str | None = Field(default=None, max_length=500)
    comparison_id: str | None = Field(default=None, max_length=500)
    channel: str | None = Field(default=None, max_length=100)
    knowledge_query: str | None = Field(default=None, max_length=2000)
    max_tool_calls: int = Field(default=6, ge=1, le=12)


@runtime_checkable
class KnowledgeRetrievalPort(Protocol):
    """Translation boundary: platform supplies already-sanitized evidence."""

    def retrieve(self, query: str, limit: int) -> tuple[EvidenceItem, ...]: ...
