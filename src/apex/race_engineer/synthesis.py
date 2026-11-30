"""Deterministic response synthesis and insufficiency handling (AGENT-004).

The synthesizer formats evidence only. It has no model call, no numerical
operation and no access to source systems. If evidence is absent, invalid or
uncited, it returns a typed insufficiency response instead of a plausible guess.
"""

from __future__ import annotations

from collections.abc import Sequence

from apex.race_engineer.contracts import (
    MODEL_VERSION,
    PROMPT_VERSION,
    TOOL_MANIFEST_VERSION,
    AgentResponse,
    Citation,
    Claim,
    ClaimStatus,
    EvidenceItem,
    EvidenceKind,
    Intent,
    ResponseStatus,
    ValidationReport,
    ValidationStatus,
)

MAX_CLAIMS = 4


class ResponseSynthesizer:
    """Render cited claims from validated evidence in a fixed order."""

    def synthesize(
        self,
        question: str,
        intent: Intent,
        evidence: Sequence[EvidenceItem],
        validation: ValidationReport,
        *,
        tool_manifest_version: str = TOOL_MANIFEST_VERSION,
    ) -> AgentResponse:
        if intent is Intent.CLARIFICATION:
            return self.clarification(question, intent, tool_manifest_version)
        if intent is Intent.UNSUPPORTED:
            return self.rejected(
                question, intent, ("UNSUPPORTED_REQUEST",), tool_manifest_version
            )
        if validation.status is ValidationStatus.FAIL or not evidence:
            reasons = tuple(
                dict.fromkeys(
                    [issue.code.value for issue in validation.issues]
                    + [str(warning) for warning in validation.warnings]
                )
            )
            return self.insufficient(question, intent, reasons, tool_manifest_version)

        ordered = _ordered(evidence, intent)
        claims: list[Claim] = []
        citations: list[Citation] = []
        seen_citations: set[str] = set()
        for item in ordered:
            for value in item.values[:2]:
                if value.value is None:
                    continue
                status = ClaimStatus.QUALIFIED if item.warnings else ClaimStatus.SUPPORTED
                claim_citations = tuple(
                    citation.citation_id for citation in item.citations
                )
                claims.append(
                    Claim(
                        text=_value_text(item, value.name, value.value, value.unit),
                        evidence_ids=(item.evidence_id,),
                        citation_ids=claim_citations,
                        status=status,
                    )
                )
                for citation in item.citations:
                    if citation.citation_id not in seen_citations:
                        seen_citations.add(citation.citation_id)
                        citations.append(citation)
                if len(claims) >= MAX_CLAIMS:
                    break
            if len(claims) >= MAX_CLAIMS:
                break

        if not claims:
            for item in ordered:
                if item.kind is not EvidenceKind.KNOWLEDGE or not item.citations:
                    continue
                citation = item.citations[0]
                claims.append(
                    Claim(
                        text=f"Reference: {citation.title} — {citation.section}.",
                        evidence_ids=(item.evidence_id,),
                        citation_ids=(citation.citation_id,),
                        status=(
                            ClaimStatus.QUALIFIED if item.warnings else ClaimStatus.SUPPORTED
                        ),
                    )
                )
                if citation.citation_id not in seen_citations:
                    seen_citations.add(citation.citation_id)
                    citations.append(citation)
                if len(claims) >= MAX_CLAIMS:
                    break

        if not claims:
            return self.insufficient(
                question, intent, ("NO_SUPPORTED_CLAIMS",), tool_manifest_version
            )

        warnings = tuple(
            dict.fromkeys(
                [warning for item in ordered for warning in item.warnings]
                + list(validation.warnings)
            )
        )
        lines = ["Evidence-grounded answer:"]
        for claim in claims:
            refs = " ".join(f"[{ref}]" for ref in claim.evidence_ids + claim.citation_ids)
            lines.append(f"- {claim.text} {refs}".rstrip())
        if warnings:
            lines.append("Warnings: " + ", ".join(sorted(warnings)))
        return AgentResponse(
            status=ResponseStatus.ANSWERED,
            answer="\n".join(lines),
            claims=tuple(claims),
            citations=tuple(citations),
            warnings=warnings,
            intent=intent,
            question=question,
            prompt_version=PROMPT_VERSION,
            model_version=MODEL_VERSION,
            tool_manifest_version=tool_manifest_version,
        )

    def insufficient(
        self,
        question: str,
        intent: Intent,
        reasons: Sequence[str],
        tool_manifest_version: str = TOOL_MANIFEST_VERSION,
    ) -> AgentResponse:
        cleaned = tuple(dict.fromkeys(reason for reason in reasons if reason))
        answer = "I cannot answer this from the available evidence."
        if cleaned:
            answer += " Reasons: " + ", ".join(sorted(cleaned)) + "."
        return AgentResponse(
            status=ResponseStatus.INSUFFICIENT_EVIDENCE,
            answer=answer,
            warnings=cleaned,
            intent=intent,
            question=question,
            prompt_version=PROMPT_VERSION,
            model_version=MODEL_VERSION,
            tool_manifest_version=tool_manifest_version,
        )

    def clarification(
        self,
        question: str,
        intent: Intent,
        tool_manifest_version: str = TOOL_MANIFEST_VERSION,
    ) -> AgentResponse:
        return AgentResponse(
            status=ResponseStatus.CLARIFICATION_REQUIRED,
            answer=(
                "Please provide a session or comparison reference and a specific "
                "channel, sector, corner or document question."
            ),
            warnings=("MISSING_CONTEXT",),
            intent=intent,
            question=question,
            prompt_version=PROMPT_VERSION,
            model_version=MODEL_VERSION,
            tool_manifest_version=tool_manifest_version,
        )

    def rejected(
        self,
        question: str,
        intent: Intent,
        reasons: Sequence[str],
        tool_manifest_version: str = TOOL_MANIFEST_VERSION,
    ) -> AgentResponse:
        cleaned = tuple(dict.fromkeys(reason for reason in reasons if reason))
        return AgentResponse(
            status=ResponseStatus.REJECTED,
            answer="This request was rejected by the evidence guardrails.",
            warnings=cleaned,
            intent=intent,
            question=question,
            prompt_version=PROMPT_VERSION,
            model_version=MODEL_VERSION,
            tool_manifest_version=tool_manifest_version,
        )


def _value_text(item: EvidenceItem, name: str, value: float, unit: str) -> str:
    number = f"{value:g}"
    prefix = f"{item.channel} " if item.channel else ""
    suffix = " (comparison minus reference)" if "delta" in name else ""
    return f"{prefix}{name}: {number} {unit}{suffix}."


def _ordered(evidence: Sequence[EvidenceItem], intent: Intent) -> tuple[EvidenceItem, ...]:
    priority: dict[Intent, tuple[EvidenceKind, ...]] = {
        Intent.LAP_COMPARISON: (
            EvidenceKind.LAP_DELTA,
            EvidenceKind.SECTOR_DELTA,
            EvidenceKind.CORNER_METRIC,
            EvidenceKind.CHANNEL_TRACE,
            EvidenceKind.DATA_QUALITY,
        ),
        Intent.SECTOR_ANALYSIS: (EvidenceKind.SECTOR_DELTA, EvidenceKind.LAP_DELTA),
        Intent.CORNER_ANALYSIS: (EvidenceKind.CORNER_METRIC,),
        Intent.CHANNEL_ANALYSIS: (EvidenceKind.CHANNEL_TRACE,),
        Intent.ANOMALY_DETECTION: (EvidenceKind.ANOMALY,),
        Intent.DATA_QUALITY: (EvidenceKind.DATA_QUALITY,),
        Intent.KNOWLEDGE_EXPLANATION: (EvidenceKind.KNOWLEDGE,),
    }
    kinds = priority.get(intent, ())
    return tuple(
        sorted(
            evidence,
            key=lambda item: (
                kinds.index(item.kind) if item.kind in kinds else len(kinds),
                item.evidence_id,
            ),
        )
    )
