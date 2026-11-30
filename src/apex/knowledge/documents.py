"""Document registration and validation for the knowledge base (RAG-001).

Only explicitly approved documents are accepted. Content identity is a SHA-256
hash of the exact text; a changed document under an existing identifier is a
drift error and must be registered under a new identifier. All logs use safe
identifiers and hashes, never document bodies.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime
from enum import StrEnum

from apex.knowledge.contracts import (
    DocumentRepositoryPort,
    LicenseStatus,
    RawDocument,
    SourceDocument,
    compute_content_hash,
    utc_now,
)

LOG = logging.getLogger("apex.knowledge.documents")


class DocumentIngestionErrorCode(StrEnum):
    UNSUPPORTED_LICENSE = "UNSUPPORTED_LICENSE"
    CONTENT_DRIFT = "CONTENT_DRIFT"


class DocumentIngestionError(Exception):
    """A bounded, sanitized document registration failure."""

    def __init__(
        self, code: DocumentIngestionErrorCode, message: str, details: dict[str, str]
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details


class InMemoryDocumentRepository:
    """Local-development document store; not a durable system of record."""

    def __init__(self) -> None:
        self._documents: dict[str, SourceDocument] = {}

    def upsert(self, document: SourceDocument) -> None:
        self._documents[document.document_id] = document

    def get(self, document_id: str) -> SourceDocument | None:
        return self._documents.get(document_id)

    def all(self) -> tuple[SourceDocument, ...]:
        return tuple(
            self._documents[key] for key in sorted(self._documents) if self._documents[key]
        )


class DocumentIngestionService:
    """Validate raw source metadata and persist an immutable document snapshot."""

    def __init__(
        self,
        repository: DocumentRepositoryPort,
        *,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self._repository = repository
        self._clock = clock

    def ingest(
        self,
        raw: RawDocument,
        *,
        correlation_id: str | None = None,
    ) -> SourceDocument:
        """Register one approved document or raise a typed failure."""
        if raw.license_status is not LicenseStatus.APPROVED:
            LOG.warning(
                "knowledge_document_rejected reason=unsupported_license "
                "document_id=%s license_status=%s correlation_id=%s",
                raw.document_id,
                raw.license_status.value,
                correlation_id or "unknown",
            )
            raise DocumentIngestionError(
                DocumentIngestionErrorCode.UNSUPPORTED_LICENSE,
                "only approved documents may be indexed",
                {"document_id": raw.document_id, "field": "license_status"},
            )

        content_hash = compute_content_hash(raw.text)
        existing = self._repository.get(raw.document_id)
        if existing is not None and existing.content_hash != content_hash:
            LOG.warning(
                "knowledge_document_rejected reason=content_drift document_id=%s "
                "correlation_id=%s",
                raw.document_id,
                correlation_id or "unknown",
            )
            raise DocumentIngestionError(
                DocumentIngestionErrorCode.CONTENT_DRIFT,
                "document_id already registered with different content",
                {"document_id": raw.document_id, "field": "text"},
            )

        document = SourceDocument(
            document_id=raw.document_id,
            title=raw.title,
            source_url=str(raw.source_url),
            publisher=raw.publisher,
            publication_date=raw.publication_date,
            license_status=raw.license_status,
            section=raw.section,
            page=raw.page,
            content_type=raw.content_type,
            text=raw.text,
            content_hash=content_hash,
            ingested_at=self._clock(),
        )
        self._repository.upsert(document)
        LOG.info(
            "knowledge_document_ingested document_id=%s content_hash=%s "
            "correlation_id=%s",
            document.document_id,
            document.content_hash[:12],
            correlation_id or "unknown",
        )
        return document
