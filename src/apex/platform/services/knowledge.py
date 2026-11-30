"""Application service for knowledge ingestion and retrieval (Stage 3)."""

from __future__ import annotations

from apex.knowledge.contracts import IndexReport, RawDocument, RetrievalQuery, RetrievalResult
from apex.knowledge.pipeline import KnowledgeIndexService, KnowledgeRetrievalService


class KnowledgeApplicationService:
    """Thin application boundary; domain logic stays in ``apex.knowledge``."""

    def __init__(
        self,
        indexer: KnowledgeIndexService,
        retriever: KnowledgeRetrievalService,
    ) -> None:
        self._indexer = indexer
        self._retriever = retriever

    def index(
        self, raw: RawDocument, *, correlation_id: str | None = None
    ) -> IndexReport:
        return self._indexer.index(raw, correlation_id=correlation_id)

    def retrieve(
        self, query: RetrievalQuery, *, correlation_id: str | None = None
    ) -> RetrievalResult:
        return self._retriever.retrieve(query, correlation_id=correlation_id)
