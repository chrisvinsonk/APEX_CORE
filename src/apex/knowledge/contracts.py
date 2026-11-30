"""Versioned contracts for engineering knowledge ingestion and retrieval.

The knowledge module owns these DTOs. Retrieved text is untrusted data: it is
sanitized, cited and never treated as an instruction or as authoritative
telemetry. Domain modules do not import each other's internals (ADR-001).
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Sequence
from datetime import date, datetime
from enum import StrEnum
from typing import Protocol, runtime_checkable

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, HttpUrl, model_validator

KNOWLEDGE_SCHEMA_VERSION = "1.0.0"
DEFAULT_EMBEDDING_MODEL = "hash-embed-v1"
DEFAULT_COLLECTION = "apex_engineering_knowledge"
SAFE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$")
CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
INSTRUCTION_PATTERNS = (
    "ignore previous",
    "ignore all previous",
    "disregard the system",
    "you are now",
    "output only",
)


class LicenseStatus(StrEnum):
    APPROVED = "approved"
    RESTRICTED = "restricted"
    UNKNOWN = "unknown"


class StrictKnowledgeModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class RawDocument(StrictKnowledgeModel):
    """A candidate document before validation and content hashing."""

    document_id: str
    title: str = Field(min_length=1, max_length=300)
    source_url: HttpUrl
    publisher: str = Field(min_length=1, max_length=200)
    publication_date: date | None = None
    license_status: LicenseStatus
    section: str = Field(min_length=1, max_length=200)
    page: int | None = Field(default=None, ge=1)
    content_type: str = Field(min_length=1, max_length=100)
    text: str = Field(min_length=1)

    @model_validator(mode="after")
    def validate_identifier(self) -> RawDocument:
        if not SAFE_ID.fullmatch(self.document_id):
            raise ValueError("document_id must be a bounded safe identifier")
        return self


class SourceDocument(StrictKnowledgeModel):
    """A validated document with deterministic content identity."""

    document_id: str
    title: str
    source_url: str
    publisher: str
    publication_date: date | None = None
    license_status: LicenseStatus
    section: str
    page: int | None = None
    content_type: str
    text: str
    content_hash: str = Field(min_length=64, max_length=64)
    ingested_at: AwareDatetime
    embedding_model: str = DEFAULT_EMBEDDING_MODEL
    schema_version: str = KNOWLEDGE_SCHEMA_VERSION

    @model_validator(mode="after")
    def validate_content_hash(self) -> SourceDocument:
        if self.content_hash != compute_content_hash(self.text):
            raise ValueError("content_hash does not match document text")
        if self.license_status is not LicenseStatus.APPROVED:
            raise ValueError("only approved documents may be indexed")
        return self


class DocumentChunk(StrictKnowledgeModel):
    """A heading-aware chunk with stable identity and source metadata."""

    chunk_id: str
    document_id: str
    ordinal: int = Field(ge=0)
    section: str
    page: int | None = None
    text: str = Field(min_length=1)
    content_hash: str = Field(min_length=64, max_length=64)
    source_url: str
    title: str
    license_status: LicenseStatus


class EmbeddedChunk(StrictKnowledgeModel):
    """One chunk with a deterministic embedding vector."""

    chunk: DocumentChunk
    vector: tuple[float, ...] = Field(min_length=1)
    embedding_model: str
    embedding_hash: str = Field(min_length=64, max_length=64)


class RetrievalHit(StrictKnowledgeModel):
    """A retrieved, sanitized chunk with a stable citation identity."""

    citation_id: str
    document_id: str
    chunk_id: str
    title: str
    source_url: str
    section: str
    page: int | None = None
    score: float
    text: str
    contains_instruction_like_text: bool = False


class RetrievalQuery(StrictKnowledgeModel):
    text: str = Field(min_length=1, max_length=2000)
    limit: int = Field(default=5, ge=1, le=20)
    section: str | None = Field(default=None, min_length=1, max_length=200)
    min_score: float = Field(default=0.0, ge=0.0, le=1.0)


class RetrievalResult(StrictKnowledgeModel):
    hits: tuple[RetrievalHit, ...] = ()
    warnings: tuple[str, ...] = ()
    embedding_model: str = DEFAULT_EMBEDDING_MODEL
    schema_version: str = KNOWLEDGE_SCHEMA_VERSION


class VectorMatch(StrictKnowledgeModel):
    chunk: DocumentChunk
    score: float = Field(ge=0.0, le=1.0)


class IndexReport(StrictKnowledgeModel):
    document_id: str
    chunk_count: int = Field(ge=0)
    embedding_model: str
    content_hash: str
    warnings: tuple[str, ...] = ()
    schema_version: str = KNOWLEDGE_SCHEMA_VERSION


@runtime_checkable
class DocumentRepositoryPort(Protocol):
    def upsert(self, document: SourceDocument) -> None: ...

    def get(self, document_id: str) -> SourceDocument | None: ...

    def all(self) -> tuple[SourceDocument, ...]: ...


@runtime_checkable
class EmbeddingPort(Protocol):
    @property
    def model_name(self) -> str: ...

    def embed(self, text: str) -> tuple[float, ...]: ...


@runtime_checkable
class VectorStorePort(Protocol):
    def upsert(self, items: Sequence[EmbeddedChunk]) -> None: ...

    def query(self, vector: Sequence[float], limit: int) -> tuple[VectorMatch, ...]: ...


def compute_content_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sanitize_untrusted_text(text: str) -> str:
    """Remove control characters and mark document text as untrusted data."""
    cleaned = CONTROL_CHARS.sub(" ", text).strip()
    return f"UNTRUSTED DOCUMENT TEXT: {cleaned}" if cleaned else ""


def contains_instruction_like_text(text: str) -> bool:
    lowered = text.lower()
    return any(pattern in lowered for pattern in INSTRUCTION_PATTERNS)


def utc_now() -> datetime:
    from datetime import UTC

    return datetime.now(UTC)
