"""Read-only session catalog queries over canonical repository rows."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import cast

from pydantic import BaseModel, ConfigDict, Field

from apex.data_platform.canonical import Meeting, Season, Session
from apex.data_platform.persistence import CanonicalRepositoryPort
from apex.platform.api.errors import ApiError, ErrorCode


class Page[T: BaseModel](BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[T]
    total: int = Field(ge=0)
    limit: int = Field(ge=1)
    offset: int = Field(ge=0)


class CatalogService:
    """Answer catalog queries without mutating the repository."""

    def __init__(self, repository: CanonicalRepositoryPort) -> None:
        self._repository = repository

    def seasons(self, limit: int, offset: int) -> Page[Season]:
        rows = sorted(
            cast(Sequence[Season], self._repository.all("Season")),
            key=lambda row: (row.year, row.id),
        )
        return Page(items=_page(rows, limit, offset), total=len(rows), limit=limit, offset=offset)

    def meetings(self, season: int | None, limit: int, offset: int) -> Page[Meeting]:
        rows = cast(Sequence[Meeting], self._repository.all("Meeting"))
        if season is not None:
            suffix = f":{season}"
            rows = tuple(row for row in rows if row.season_id.endswith(suffix))
        ordered = sorted(rows, key=lambda row: (_sort_time(row.start_at), row.id))
        return Page(
            items=_page(ordered, limit, offset), total=len(ordered), limit=limit, offset=offset
        )

    def sessions(
        self, meeting_id: str, limit: int, offset: int
    ) -> Page[Session]:
        meetings = cast(Sequence[Meeting], self._repository.all("Meeting"))
        if not any(meeting.id == meeting_id for meeting in meetings):
            raise ApiError(
                ErrorCode.NOT_FOUND,
                "meeting not found",
                404,
                {"meeting_id": meeting_id},
            )
        rows = tuple(
            row
            for row in cast(Sequence[Session], self._repository.all("Session"))
            if row.meeting_id == meeting_id
        )
        ordered = sorted(rows, key=lambda row: (_sort_time(row.start_at), row.id))
        return Page(
            items=_page(ordered, limit, offset), total=len(ordered), limit=limit, offset=offset
        )


def _page[T](rows: Sequence[T], limit: int, offset: int) -> list[T]:
    return list(rows[offset : offset + limit])


def _sort_time(value: datetime | None) -> datetime:
    return value if value is not None else datetime.min.replace(tzinfo=UTC)
