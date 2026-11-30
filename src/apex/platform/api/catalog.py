"""Session catalog endpoints (API-001).

Routes do no domain work: they validate query parameters, call the catalog
application service and return versioned canonical schemas. Unknown identifiers
produce an empty page or a stable NOT_FOUND error through the shared envelope.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query

from apex.data_platform.canonical import Meeting, Season, Session
from apex.platform.api.errors import ERROR_RESPONSES
from apex.platform.services.catalog import CatalogService, Page

MAX_PAGE_SIZE = 200


def create_catalog_router(service: CatalogService) -> APIRouter:
    """Build the catalog router with an injected read-only service."""
    router = APIRouter(prefix="/api/v1", tags=["catalog"])

    @router.get("/seasons", response_model=Page[Season], responses=ERROR_RESPONSES)
    def list_seasons(
        limit: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = 50,
        offset: Annotated[int, Query(ge=0)] = 0,
    ) -> Page[Season]:
        return service.seasons(limit, offset)

    @router.get("/meetings", response_model=Page[Meeting], responses=ERROR_RESPONSES)
    def list_meetings(
        season: Annotated[int | None, Query(ge=1950, le=2100)] = None,
        limit: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = 50,
        offset: Annotated[int, Query(ge=0)] = 0,
    ) -> Page[Meeting]:
        return service.meetings(season, limit, offset)

    @router.get("/sessions", response_model=Page[Session], responses=ERROR_RESPONSES)
    def list_sessions(
        meeting_id: Annotated[str, Query(min_length=1, max_length=200)],
        limit: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = 50,
        offset: Annotated[int, Query(ge=0)] = 0,
    ) -> Page[Session]:
        return service.sessions(meeting_id, limit, offset)

    return router
