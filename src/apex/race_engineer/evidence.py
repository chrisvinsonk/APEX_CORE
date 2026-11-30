"""Evidence validation and citation checks (AGENT-003).

Validation is deterministic and conservative. A numeric claim must reference an
observed evidence ID and a citation; unsupported channels, null values and
instruction-like document text are surfaced as explicit issues rather than
silently repaired or used as model knowledge.
"""

from __future__ import annotations

from collections.abc import Sequence

from apex.race_engineer.contracts import (
    Claim,
    ClaimStatus,
    EvidenceItem,
    Issue,
    IssueCode,
    ValidationReport,
    ValidationStatus,
)
from apex.race_engineer.tools import SUPPORTED_CHANNELS

FAIL_CODES = frozenset(
    {
        IssueCode.NO_EVIDENCE,
        IssueCode.DUPLICATE_EVIDENCE_ID,
        IssueCode.DUPLICATE_CITATION,
        IssueCode.MISSING_EVIDENCE_REF,
        IssueCode.UNKNOWN_EVIDENCE_REF,
        IssueCode.MISSING_CITATION,
        IssueCode.UNKNOWN_CITATION,
        IssueCode.UNSUPPORTED_CHANNEL,
        IssueCode.INSTRUCTION_LIKE_TEXT,
        IssueCode.INVALID_EVIDENCE,
    }
)


class EvidenceValidator:
    """Validate evidence and claims before any response is emitted."""

    def __init__(self, allowed_channels: frozenset[str] = SUPPORTED_CHANNELS) -> None:
        self._allowed_channels = allowed_channels

    def validate(
        self,
        evidence: Sequence[EvidenceItem],
        *,
        claims: Sequence[Claim] = (),
        require_citations: bool = True,
    ) -> ValidationReport:
        issues: list[Issue] = []
        warnings: list[str] = []

        if not evidence:
            issues.append(_issue(IssueCode.NO_EVIDENCE, "no evidence was supplied"))

        evidence_ids: set[str] = set()
        citation_ids: set[str] = set()
        for item in evidence:
            warnings.extend(item.warnings)
            if item.evidence_id in evidence_ids:
                issues.append(
                    _issue(
                        IssueCode.DUPLICATE_EVIDENCE_ID,
                        "evidence id is not unique",
                        item.evidence_id,
                    )
                )
            evidence_ids.add(item.evidence_id)

            if not item.valid:
                issues.append(
                    _issue(
                        IssueCode.INVALID_EVIDENCE,
                        "evidence item is marked invalid",
                        item.evidence_id,
                    )
                )
            if item.contains_instruction_like_text:
                issues.append(
                    _issue(
                        IssueCode.INSTRUCTION_LIKE_TEXT,
                        "document text contains instruction-like content",
                        item.evidence_id,
                    )
                )
            if item.channel is not None and item.channel not in self._allowed_channels:
                issues.append(
                    _issue(
                        IssueCode.UNSUPPORTED_CHANNEL,
                        "requested channel is not available in the public contract",
                        item.evidence_id,
                    )
                )
            for value in item.values:
                if value.value is None:
                    issues.append(
                        _issue(
                            IssueCode.NULL_NUMERIC_VALUE,
                            f"numeric value {value.name} is not observed",
                            item.evidence_id,
                        )
                    )
            for citation in item.citations:
                if citation.citation_id in citation_ids:
                    issues.append(
                        _issue(
                            IssueCode.DUPLICATE_CITATION,
                            "citation id is not unique",
                            item.evidence_id,
                        )
                    )
                citation_ids.add(citation.citation_id)

        for claim in claims:
            if not claim.evidence_ids:
                issues.append(
                    _issue(IssueCode.MISSING_EVIDENCE_REF, "claim has no evidence reference")
                )
            for identifier in claim.evidence_ids:
                if identifier not in evidence_ids:
                    issues.append(
                        _issue(
                            IssueCode.UNKNOWN_EVIDENCE_REF,
                            "claim references unknown evidence",
                            identifier,
                        )
                    )
            if require_citations and claim.status is not ClaimStatus.UNSUPPORTED:
                if not claim.citation_ids:
                    issues.append(
                        _issue(IssueCode.MISSING_CITATION, "claim has no citation")
                    )
                for identifier in claim.citation_ids:
                    if identifier not in citation_ids:
                        issues.append(
                            _issue(
                                IssueCode.UNKNOWN_CITATION,
                                "claim references unknown citation",
                                identifier,
                            )
                        )

        return ValidationReport(
            status=_status(issues),
            issues=tuple(issues),
            warnings=tuple(dict.fromkeys(warnings)),
        )


def _issue(code: IssueCode, message: str, evidence_id: str | None = None) -> Issue:
    return Issue(code=code, message=message, evidence_id=evidence_id)


def _status(issues: Sequence[Issue]) -> ValidationStatus:
    if any(issue.code in FAIL_CODES for issue in issues):
        return ValidationStatus.FAIL
    if issues:
        return ValidationStatus.QUALIFIED
    return ValidationStatus.PASS
