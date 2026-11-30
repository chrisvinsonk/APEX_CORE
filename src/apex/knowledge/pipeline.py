"""Knowledge indexing and retrieval services (RAG-001–RAG-003).

Indexing is deterministic and local: validate document, chunk by heading,
embed with the injected model and upsert through the injected vector port.
Retrieval sanitizes all document text, returns stable citation IDs and flags
instruction-like content instead of obeying it.
"""

from __future__ import annotations

import hashlib
import logging

from apex.knowledge.chunking import ChunkConfig, chunk_document
from apex.knowledge.contracts import (
    EmbeddingPort,
    IndexReport,
    RawDocument,
    RetrievalHit,
    RetrievalQuery,
    RetrievalResult,
    SourceDocument,
    VectorStorePort,
    contains_instruction_like_text,
    sanitize_untrusted_text,
)
from apex.knowledge.documents import DocumentIngestionService
from apex.knowledge.embeddings import embed_chunk

LOG = logging.getLogger("apex.knowledge.pipeline")


class KnowledgeIndexService:
    """Compose document ingestion, chunking, embedding and vector upsert."""

    def __init__(
        self,
        documents: DocumentIngestionService,
        vectors: VectorStorePort,
        embedding: EmbeddingPort,
        *,
        chunk_config: ChunkConfig | None = None,
    ) -> None:
        self._documents = documents
        self._vectors = vectors
        self._embedding = embedding
        self._chunk_config = chunk_config or ChunkConfig()

    def index(
        self, raw: RawDocument, *, correlation_id: str | None = None
    ) -> IndexReport:
        """Index one document and report exact counts and warnings."""
        document: SourceDocument = self._documents.ingest(
            raw, correlation_id=correlation_id
        )
        chunk_result = chunk_document(document, self._chunk_config)
        embedded = tuple(
            embed_chunk(chunk, self._embedding) for chunk in chunk_result.chunks
        )
        if embedded:
            self._vectors.upsert(embedded)
        else:
            LOG.warning(
                "knowledge_index_empty document_id=%s correlation_id=%s",
                document.document_id,
                correlation_id or "unknown",
            )
        LOG.info(
            "knowledge_indexed document_id=%s chunk_count=%s correlation_id=%s",
            document.document_id,
            len(embedded),
            correlation_id or "unknown",
        )
        return IndexReport(
            document_id=document.document_id,
            chunk_count=len(embedded),
            embedding_model=self._embedding.model_name,
            content_hash=document.content_hash,
            warnings=chunk_result.warnings,
        )


class KnowledgeRetrievalService:
    """Retrieve sanitized, citation-bearing chunks through a vector port."""

    def __init__(self, vectors: VectorStorePort, embedding: EmbeddingPort) -> None:
        self._vectors = vectors
        self._embedding = embedding

    def retrieve(
        self, query: RetrievalQuery, *, correlation_id: str | None = None
    ) -> RetrievalResult:
        """Return at most ``query.limit`` sanitized hits and explicit warnings."""
        vector = self._embedding.embed(query.text)
        matches = self._vectors.query(vector, query.limit)
        hits: list[RetrievalHit] = []
        warnings: list[str] = []
        for match in matches:
            if match.score < query.min_score:
                continue
            if query.section is not None and match.chunk.section != query.section:
                continue
            text = sanitize_untrusted_text(match.chunk.text)
            if not text:
                continue
            flagged = contains_instruction_like_text(match.chunk.text)
            if flagged:
                identifier = _citation_id(match.chunk.document_id, match.chunk.chunk_id)
                warnings.append(f"INSTRUCTION_LIKE_TEXT:{identifier}")
            hits.append(
                RetrievalHit(
                    citation_id=_citation_id(match.chunk.document_id, match.chunk.chunk_id),
                    document_id=match.chunk.document_id,
                    chunk_id=match.chunk.chunk_id,
                    title=match.chunk.title,
                    source_url=match.chunk.source_url,
                    section=match.chunk.section,
                    page=match.chunk.page,
                    score=round(match.score, 12),
                    text=text,
                    contains_instruction_like_text=flagged,
                )
            )
            if len(hits) >= query.limit:
                break
        if not hits:
            warnings.append("NO_RETRIEVED_EVIDENCE")
        LOG.info(
            "knowledge_retrieved hit_count=%s correlation_id=%s",
            len(hits),
            correlation_id or "unknown",
        )
        return RetrievalResult(
            hits=tuple(hits),
            warnings=tuple(dict.fromkeys(warnings)),
            embedding_model=self._embedding.model_name,
        )


def _citation_id(document_id: str, chunk_id: str) -> str:
    digest = hashlib.sha256(f"{document_id}|{chunk_id}".encode()).hexdigest()[:16]
    return f"K-{digest}"
