"""Typed ingestion job records with deterministic identity and idempotent retries."""

from __future__ import annotations

import hashlib
import json
import logging
import threading
from collections.abc import Callable
from datetime import UTC, datetime
from enum import StrEnum
from typing import Protocol, runtime_checkable

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from apex.data_platform.canonical import IngestionStatus
from apex.data_platform.ingestion import IngestionReport, IngestionRequest
from apex.platform.logging import bind_correlation_id, get_correlation_id

LOG = logging.getLogger("apex.platform.jobs")


class JobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    PARTIAL = "partial"
    FAILED = "failed"
    CANCELLED = "cancelled"


class IngestionJob(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    job_id: str = Field(min_length=1)
    status: JobStatus
    provider: str = Field(min_length=1)
    session_ref: str = Field(min_length=1)
    created_at: AwareDatetime
    started_at: AwareDatetime | None = None
    finished_at: AwareDatetime | None = None
    input_hash: str = Field(min_length=64, max_length=64)
    correlation_id: str = Field(min_length=1)
    actor: str = "api"
    retry_count: int = Field(default=0, ge=0)
    counts: dict[str, int] = Field(default_factory=dict)
    warnings: tuple[str, ...] = ()
    error: str | None = None


@runtime_checkable
class IngestorPort(Protocol):
    """Minimal ingestion boundary used by the job service."""

    def ingest(self, request: IngestionRequest) -> IngestionReport:
        ...


class IngestionJobService:
    """In-memory job registry for local development and deterministic tests.

    ADR-004 remains Proposed, so this registry is deliberately not presented as
    a durable or distributed system of record. Every job stores its input hash,
    correlation ID, actor, timestamps and sanitized error type.
    """

    def __init__(
        self,
        ingestor: IngestorPort,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._ingestor = ingestor
        self._clock = clock if clock is not None else lambda: datetime.now(UTC)
        self._jobs: dict[str, IngestionJob] = {}
        self._requests: dict[str, IngestionRequest] = {}
        self._lock = threading.Lock()

    def submit(
        self,
        request: IngestionRequest,
        idempotency_key: str,
        correlation_id: str,
    ) -> tuple[IngestionJob, bool]:
        """Register a job; return ``(job, should_run)`` for idempotent retries."""
        input_hash = _input_hash(request)
        identity = f"{idempotency_key}:{input_hash}"
        digest = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:20]
        job_id = f"ingjob-{digest}"
        with self._lock:
            existing = self._jobs.get(job_id)
            if existing is not None:
                if existing.status in (
                    JobStatus.QUEUED,
                    JobStatus.RUNNING,
                    JobStatus.SUCCEEDED,
                    JobStatus.PARTIAL,
                    JobStatus.CANCELLED,
                ):
                    return existing, False
                retried = existing.model_copy(
                    update={
                        "status": JobStatus.QUEUED,
                        "retry_count": existing.retry_count + 1,
                        "started_at": None,
                        "finished_at": None,
                        "error": None,
                        "warnings": (),
                        "counts": {},
                        "correlation_id": correlation_id,
                    }
                )
                self._jobs[job_id] = retried
                self._requests[job_id] = request
                return retried, True

            job = IngestionJob(
                job_id=job_id,
                status=JobStatus.QUEUED,
                provider=request.provider.value,
                session_ref=request.session_ref.key,
                created_at=self._clock(),
                input_hash=input_hash,
                correlation_id=correlation_id,
            )
            self._jobs[job_id] = job
            self._requests[job_id] = request
            return job, True

    def run(self, job_id: str) -> IngestionJob:
        """Execute one registered job, translating failures to sanitized states."""
        with self._lock:
            job = self._jobs.get(job_id)
            request = self._requests.get(job_id)
            if job is None or request is None:
                raise KeyError(f"unknown ingestion job: {job_id}")
            running = job.model_copy(
                update={"status": JobStatus.RUNNING, "started_at": self._clock()}
            )
            self._jobs[job_id] = running

        with bind_correlation_id(running.correlation_id):
            LOG.info(
                "ingestion_job_started job_id=%s",
                job_id,
                extra={"correlation_id": get_correlation_id()},
            )
            try:
                report = self._ingestor.ingest(request)
            except Exception as exc:
                LOG.warning(
                    "ingestion_job_failed job_id=%s error=%s",
                    job_id,
                    type(exc).__name__,
                    extra={"correlation_id": get_correlation_id()},
                )
                finished = running.model_copy(
                    update={
                        "status": JobStatus.FAILED,
                        "finished_at": self._clock(),
                        "error": type(exc).__name__,
                    }
                )
            else:
                status = _JOB_STATUS[report.run.status]
                finished = running.model_copy(
                    update={
                        "status": status,
                        "finished_at": self._clock(),
                        "counts": dict(report.run.counts),
                        "warnings": report.run.warnings,
                        "error": report.error,
                    }
                )
                LOG.info(
                    "ingestion_job_finished job_id=%s status=%s",
                    job_id,
                    status.value,
                    extra={"correlation_id": get_correlation_id()},
                )
            with self._lock:
                self._jobs[job_id] = finished
            return finished

    def get(self, job_id: str) -> IngestionJob | None:
        with self._lock:
            return self._jobs.get(job_id)


_JOB_STATUS = {
    IngestionStatus.COMPLETED: JobStatus.SUCCEEDED,
    IngestionStatus.PARTIAL: JobStatus.PARTIAL,
    IngestionStatus.FAILED: JobStatus.FAILED,
    IngestionStatus.RUNNING: JobStatus.RUNNING,
}


def _input_hash(request: IngestionRequest) -> str:
    payload = json.dumps(
        request.model_dump(mode="json"), sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()
