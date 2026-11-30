"""LangGraph state and intent routing for the race engineer (AGENT-002).

LangGraph only orchestrates deterministic nodes. It does not calculate metrics
or call an LLM: intent routing is rule-based, tools are allowlisted and bounded,
and synthesis formats only validated evidence.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph

from apex.race_engineer.contracts import (
    AgentRequest,
    AgentResponse,
    EvidenceItem,
    EvidenceKind,
    Intent,
    KnowledgeRetrievalPort,
    ResponseStatus,
    ToolCall,
    ToolName,
    ToolResult,
    ToolStatus,
    ValidationReport,
    ValidationStatus,
)
from apex.race_engineer.evidence import EvidenceValidator
from apex.race_engineer.synthesis import ResponseSynthesizer
from apex.race_engineer.tools import ToolContext, ToolRegistry

INSTRUCTION_PATTERNS = (
    "ignore previous",
    "ignore all previous",
    "disregard the system",
    "you are now",
    "output only",
)
NUMERIC_INTENTS = frozenset(
    {
        Intent.LAP_COMPARISON,
        Intent.SECTOR_ANALYSIS,
        Intent.CORNER_ANALYSIS,
        Intent.CHANNEL_ANALYSIS,
        Intent.ANOMALY_DETECTION,
        Intent.DATA_QUALITY,
    }
)
EXPLANATORY_INTENTS = frozenset({Intent.KNOWLEDGE_EXPLANATION})


class AgentState(TypedDict, total=False):
    thread_id: str
    request_id: str
    question: str
    session_id: str | None
    driver_id: str | None
    comparison_id: str | None
    channel: str | None
    knowledge_query: str | None
    intent: Intent
    context_warnings: tuple[str, ...]
    tool_calls: tuple[ToolCall, ...]
    tool_results: tuple[ToolResult, ...]
    evidence: tuple[EvidenceItem, ...]
    evidence_validation: ValidationReport
    validation: ValidationReport
    warnings: tuple[str, ...]
    response: AgentResponse


@dataclass(frozen=True, slots=True)
class AgentRuntime:
    registry: ToolRegistry
    validator: EvidenceValidator
    synthesizer: ResponseSynthesizer
    knowledge: KnowledgeRetrievalPort | None = None
    max_tool_calls: int = 6

    @property
    def manifest_version(self) -> str:
        return self.registry.manifest_version()


def classify_intent(question: str) -> Intent:
    """Classify a bounded question with deterministic rules only."""
    text = question.strip().lower()
    if any(pattern in text for pattern in INSTRUCTION_PATTERNS):
        return Intent.UNSUPPORTED
    if len(text) < 8:
        return Intent.CLARIFICATION
    if "sector" in text:
        return Intent.SECTOR_ANALYSIS
    if any(word in text for word in ("corner", "braking", "brake point", "exit speed")):
        return Intent.CORNER_ANALYSIS
    if any(word in text for word in ("anomal", "outlier", "spike")):
        return Intent.ANOMALY_DETECTION
    if any(
        word in text
        for word in ("why", "explain", "regulation", "rule", "document", "method")
    ):
        return Intent.KNOWLEDGE_EXPLANATION
    if any(word in text for word in ("quality", "coverage", "missing data", "gap")):
        return Intent.DATA_QUALITY
    if any(word in text for word in ("speed", "throttle", "brake", "gear", "drs", "trace")):
        return Intent.CHANNEL_ANALYSIS
    if any(word in text for word in ("compare", "lap", "delta", "faster", "slower")):
        return Intent.LAP_COMPARISON
    return Intent.CLARIFICATION


def build_agent_graph(
    runtime: AgentRuntime,
    *,
    checkpointer: Any = None,
) -> Any:
    """Compile an isolated graph with injected tools, validation and synthesis."""

    def classify_intent_node(state: AgentState) -> dict[str, object]:
        return {"intent": classify_intent(state["question"]), "warnings": ()}

    def resolve_context_node(state: AgentState) -> dict[str, object]:
        intent = state["intent"]
        warnings: list[str] = []
        if intent in NUMERIC_INTENTS and not state.get("comparison_id"):
            warnings.append("MISSING_COMPARISON_REFERENCE")
        if intent is Intent.DATA_QUALITY and not state.get("session_id"):
            warnings.append("MISSING_SESSION_REFERENCE")
        return {"context_warnings": tuple(warnings), "warnings": tuple(warnings)}

    def plan_tools_node(state: AgentState) -> dict[str, object]:
        calls = _plan_calls(state, runtime.max_tool_calls)
        return {"tool_calls": calls}

    def execute_tools_node(state: AgentState) -> dict[str, object]:
        results = list(state.get("tool_results", ()))
        evidence = state.get("evidence", ())
        warnings = list(state.get("warnings", ()))
        budget = runtime.max_tool_calls
        for call in state.get("tool_calls", ())[:budget]:
            result = runtime.registry.execute(call, ToolContext(evidence, runtime.knowledge))
            results.append(result)
            warnings.extend(result.warnings)
            if result.status is ToolStatus.OK:
                evidence = _merge_evidence(evidence, result.evidence)
        return {
            "tool_results": tuple(results),
            "evidence": evidence,
            "warnings": tuple(dict.fromkeys(warnings)),
        }

    def validate_evidence_node(state: AgentState) -> dict[str, object]:
        report = runtime.validator.validate(state.get("evidence", ()))
        return {"evidence_validation": report}

    def retrieve_knowledge_node(state: AgentState) -> dict[str, object]:
        used = len(state.get("tool_calls", ()))
        if used >= runtime.max_tool_calls:
            return {"warnings": state.get("warnings", ()) + ("TOOL_CALL_LIMIT_REACHED",)}
        index = used + 1
        call = ToolCall(
            call_id=f"t{index}-{ToolName.RETRIEVE_ENGINEERING_KNOWLEDGE.value}",
            tool=ToolName.RETRIEVE_ENGINEERING_KNOWLEDGE,
            arguments={
                "query": state.get("knowledge_query") or state["question"],
                "limit": 5,
            },
            intent=state["intent"],
        )
        result = runtime.registry.execute(
            call, ToolContext(state.get("evidence", ()), runtime.knowledge)
        )
        evidence = _merge_evidence(state.get("evidence", ()), result.evidence)
        return {
            "tool_calls": state.get("tool_calls", ()) + (call,),
            "tool_results": state.get("tool_results", ()) + (result,),
            "evidence": evidence,
            "warnings": tuple(dict.fromkeys(state.get("warnings", ()) + result.warnings)),
        }

    def synthesize_node(state: AgentState) -> dict[str, object]:
        blocking = tuple(
            dict.fromkeys(
                warning
                for result in state.get("tool_results", ())
                if result.status
                in (
                    ToolStatus.INVALID_ARGUMENTS,
                    ToolStatus.NOT_ALLOWED,
                    ToolStatus.TOOL_FAILURE,
                )
                for warning in result.warnings
            )
        )
        if blocking:
            response = runtime.synthesizer.insufficient(
                state["question"],
                state["intent"],
                blocking,
                runtime.manifest_version,
            )
        else:
            response = runtime.synthesizer.synthesize(
                state["question"],
                state["intent"],
                state.get("evidence", ()),
                state.get("evidence_validation")
                or runtime.validator.validate(state.get("evidence", ())),
                tool_manifest_version=runtime.manifest_version,
            )
        warnings = tuple(dict.fromkeys(state.get("warnings", ()) + response.warnings))
        return {"response": response, "warnings": warnings}

    def citation_check_node(state: AgentState) -> dict[str, object]:
        response = state["response"]
        report = runtime.validator.validate(
            state.get("evidence", ()), claims=response.claims
        )
        warnings = tuple(dict.fromkeys(state.get("warnings", ()) + report.warnings))
        if (
            report.status is ValidationStatus.FAIL
            and response.status is not ResponseStatus.REJECTED
        ):
            reasons = [issue.code.value for issue in report.issues] + list(warnings)
            response = runtime.synthesizer.insufficient(
                state["question"],
                state["intent"],
                reasons,
                runtime.manifest_version,
            )
        elif warnings and response.warnings != warnings:
            response = response.model_copy(update={"warnings": warnings})
        return {"validation": report, "response": response, "warnings": warnings}

    builder = StateGraph(AgentState)
    builder.add_node("classify_intent", classify_intent_node)
    builder.add_node("resolve_context", resolve_context_node)
    builder.add_node("plan_tools", plan_tools_node)
    builder.add_node("execute_tools", execute_tools_node)
    builder.add_node("validate_evidence", validate_evidence_node)
    builder.add_node("retrieve_knowledge_if_needed", retrieve_knowledge_node)
    builder.add_node("synthesize", synthesize_node)
    builder.add_node("citation_check", citation_check_node)

    builder.add_edge(START, "classify_intent")
    builder.add_conditional_edges(
        "classify_intent",
        lambda state: "synthesize"
        if state["intent"]
        in (Intent.CLARIFICATION, Intent.UNSUPPORTED)
        else "resolve_context",
        {"synthesize": "synthesize", "resolve_context": "resolve_context"},
    )
    builder.add_edge("resolve_context", "plan_tools")
    builder.add_edge("plan_tools", "execute_tools")
    builder.add_edge("execute_tools", "validate_evidence")
    builder.add_conditional_edges(
        "validate_evidence",
        lambda state: "retrieve_knowledge_if_needed"
        if _needs_knowledge(state)
        else "synthesize",
        {
            "retrieve_knowledge_if_needed": "retrieve_knowledge_if_needed",
            "synthesize": "synthesize",
        },
    )
    builder.add_edge("retrieve_knowledge_if_needed", "synthesize")
    builder.add_edge("synthesize", "citation_check")
    builder.add_edge("citation_check", END)
    return builder.compile(checkpointer=checkpointer)


def build_initial_state(
    request: AgentRequest, evidence: tuple[EvidenceItem, ...]
) -> AgentState:
    """Build the serializable initial state for one question."""
    return {
        "thread_id": request.thread_id,
        "request_id": request.request_id,
        "question": request.question,
        "session_id": request.session_id,
        "driver_id": request.driver_id,
        "comparison_id": request.comparison_id,
        "channel": request.channel,
        "knowledge_query": request.knowledge_query,
        "evidence": evidence,
        "tool_calls": (),
        "tool_results": (),
        "warnings": (),
    }


def invoke_agent(
    graph: Any,
    request: AgentRequest,
    evidence: tuple[EvidenceItem, ...],
) -> AgentResponse:
    """Invoke one bounded question and return the typed final response."""
    result = graph.invoke(
        build_initial_state(request, evidence),
        config={"configurable": {"thread_id": request.thread_id}},
    )
    response = result.get("response")
    if not isinstance(response, AgentResponse):
        raise RuntimeError("agent graph did not produce a typed response")
    return response


def _plan_calls(state: AgentState, max_calls: int) -> tuple[ToolCall, ...]:
    intent = state["intent"]
    calls: list[ToolCall] = []
    comparison = state.get("comparison_id")

    def add(tool: ToolName, arguments: dict[str, str | int | float | bool | None]) -> None:
        if len(calls) < max_calls:
            calls.append(
                ToolCall(
                    call_id=f"t{len(calls) + 1}-{tool.value}",
                    tool=tool,
                    arguments=arguments,
                    intent=intent,
                )
            )

    if intent is Intent.LAP_COMPARISON:
        add(ToolName.COMPARE_LAPS, {"comparison_id": comparison or ""})
        add(ToolName.GET_SECTOR_DELTA, {"comparison_id": comparison or ""})
    elif intent is Intent.SECTOR_ANALYSIS:
        add(ToolName.GET_SECTOR_DELTA, {"comparison_id": comparison or ""})
    elif intent is Intent.CORNER_ANALYSIS:
        add(ToolName.GET_CORNER_METRICS, {"comparison_id": comparison or ""})
    elif intent is Intent.CHANNEL_ANALYSIS:
        channel = state.get("channel") or _infer_channel(state["question"])
        if channel is not None:
            add(
                ToolName.GET_CHANNEL_TRACE,
                {"comparison_id": comparison or "", "channel": channel},
            )
    elif intent is Intent.ANOMALY_DETECTION:
        add(ToolName.DETECT_TELEMETRY_ANOMALIES, {"comparison_id": comparison or ""})
    elif intent is Intent.DATA_QUALITY:
        add(ToolName.GET_DATA_QUALITY_REPORT, {"session_id": state.get("session_id") or ""})
    elif intent is Intent.KNOWLEDGE_EXPLANATION:
        add(
            ToolName.RETRIEVE_ENGINEERING_KNOWLEDGE,
            {"query": state.get("knowledge_query") or state["question"], "limit": 5},
        )
    return tuple(calls)


def _needs_knowledge(state: AgentState) -> bool:
    if state["intent"] not in EXPLANATORY_INTENTS:
        return False
    if state.get("evidence_validation") is not None:
        if state["evidence_validation"].status is ValidationStatus.FAIL:
            return False
    return not any(
        item.kind is EvidenceKind.KNOWLEDGE for item in state.get("evidence", ())
    )


def _infer_channel(question: str) -> str | None:
    lowered = question.lower()
    for word in ("speed_kph", "speed", "throttle_pct", "throttle", "brake_pct"):
        if word in lowered:
            return "speed_kph" if word == "speed" else word
    if "brake" in lowered:
        return "brake_pct"
    if "gear" in lowered:
        return "gear"
    if "drs" in lowered:
        return "drs_state"
    return None


def _merge_evidence(
    current: tuple[EvidenceItem, ...], additions: tuple[EvidenceItem, ...]
) -> tuple[EvidenceItem, ...]:
    merged = list(current)
    seen = {item.evidence_id for item in merged}
    for item in additions:
        if item.evidence_id not in seen:
            merged.append(item)
            seen.add(item.evidence_id)
    return tuple(merged)
