"""Ingestion job endpoints (API-002).

POST returns 202 with a queued job identity; GET reports the current typed job
record. Replaying the same idempotency key and body reuses the job instead of
ingesting twice; a failed job may be retried and records its retry count.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Header, Request, status
from pydantic import BaseModel, ConfigDict, Field

from apex.data_platform.ingestion import IngestionRequest
from apex.data_platform.ports import ProviderEntityRef, ProviderName
from apex.platform.api.errors import ERROR_RESPONSES, ApiError, ErrorCode
from apex.platform.jobs import IngestionJob, IngestionJobService
from apex.platform.logging import get_correlation_id

IdempotencyKey = Annotated[
    str, Header(alias="Idempotency-Key", min_length=1, max_length=64)
]


class IngestionCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider: ProviderName
    session_ref: str = Field(min_length=1, max_length=200)
    meeting_ref: str = Field(min_length=1, max_length=200)
    driver_refs: tuple[str, ...] = ()
    season_year: int = Field(ge=1950, le=2100)
    raw_payloads: dict[str, str] = Field(default_factory=dict)


def create_ingestion_router(service: IngestionJobService | None) -> APIRouter:
    """Build the ingestion router with an injectable job service."""
    router = APIRouter(prefix="/api/v1", tags=["ingestions"])

    @router.post(
        "/ingestions",
        response_model=IngestionJob,
        status_code=status.HTTP_202_ACCEPTED,
        responses=ERROR_RESPONSES,
    )
    def create_ingestion(
        payload: IngestionCreateRequest,
        background_tasks: BackgroundTasks,
        request: Request,
        idempotency_key: IdempotencyKey,
    ) -> IngestionJob:
        jobs = _service(request, service)
        ingestion_request = IngestionRequest(
            provider=payload.provider,
            session_ref=ProviderEntityRef(
                provider=payload.provider, key=payload.session_ref
            ),
            meeting_ref=ProviderEntityRef(
                provider=payload.provider, key=payload.meeting_ref
            ),
            driver_refs=tuple(
                ProviderEntityRef(provider=payload.provider, key=key)
                for key in sorted(set(payload.driver_refs))
            ),
            season_year=payload.season_year,
            raw_payloads=payload.raw_payloads,
            correlation_id=get_correlation_id(),
        )
        job, should_run = jobs.submit(
            ingestion_request,
            idempotency_key,
            get_correlation_id() or "unknown",
        )
        if should_run:
            background_tasks.add_task(jobs.run, job.job_id)
        return jobs.get(job.job_id) or job

    @router.get(
        "/ingestions/{job_id}", response_model=IngestionJob, responses=ERROR_RESPONSES
    )
    def get_ingestion(job_id: str, request: Request) -> IngestionJob:
        jobs = _service(request, service)
        job = jobs.get(job_id)
        if job is None:
            raise ApiError(
                ErrorCode.NOT_FOUND, "ingestion job not found", 404, {"job_id": job_id}
            )
        return job

    return router


def _service(request: Request, fallback: IngestionJobService | None) -> IngestionJobService:
    service = getattr(request.app.state, "ingestion_jobs", fallback)
    if service is None:
        raise ApiError(
            ErrorCode.SOURCE_UNAVAILABLE,
            "ingestion is not configured for this application instance",
            503,
        )
    return service
