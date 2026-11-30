"""Knowledge ingestion and retrieval endpoints (RAG-001–RAG-003)."""

from __future__ import annotations

from fastapi import APIRouter, Request, status

from apex.knowledge.contracts import IndexReport, RawDocument, RetrievalQuery, RetrievalResult
from apex.knowledge.documents import DocumentIngestionError, DocumentIngestionErrorCode
from apex.platform.api.errors import ERROR_RESPONSES, ApiError, ErrorCode
from apex.platform.logging import get_correlation_id
from apex.platform.services.knowledge import KnowledgeApplicationService


def create_knowledge_router(service: KnowledgeApplicationService | None) -> APIRouter:
    router = APIRouter(prefix="/api/v1", tags=["knowledge"])

    @router.post(
        "/knowledge/documents",
        response_model=IndexReport,
        status_code=status.HTTP_201_CREATED,
        responses=ERROR_RESPONSES,
    )
    def index_document(payload: RawDocument, request: Request) -> IndexReport:
        knowledge = _service(request, service)
        try:
            return knowledge.index(payload, correlation_id=_correlation_id(request))
        except DocumentIngestionError as exc:
            code = (
                ErrorCode.FORBIDDEN
                if exc.code is DocumentIngestionErrorCode.UNSUPPORTED_LICENSE
                else ErrorCode.VALIDATION_ERROR
            )
            status_code = 403 if code is ErrorCode.FORBIDDEN else 422
            raise ApiError(code, exc.message, status_code, exc.details) from exc

    @router.post(
        "/knowledge/retrieval",
        response_model=RetrievalResult,
        responses=ERROR_RESPONSES,
    )
    def retrieve(payload: RetrievalQuery, request: Request) -> RetrievalResult:
        knowledge = _service(request, service)
        return knowledge.retrieve(payload, correlation_id=_correlation_id(request))

    return router


def _service(
    request: Request, fallback: KnowledgeApplicationService | None
) -> KnowledgeApplicationService:
    service = getattr(request.app.state, "knowledge_service", fallback)
    if service is None:
        raise ApiError(
            ErrorCode.SOURCE_UNAVAILABLE,
            "knowledge retrieval is not configured for this application instance",
            503,
        )
    return service


def _correlation_id(request: Request) -> str | None:
    return get_correlation_id() or request.headers.get("X-Correlation-ID")
