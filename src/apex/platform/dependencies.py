"""Explicit application dependencies for isolated API instances."""

from __future__ import annotations

from dataclasses import dataclass

from apex.data_platform.persistence import CanonicalRepositoryPort
from apex.platform.jobs import IngestorPort


@dataclass(frozen=True, slots=True)
class ApiDependencies:
    """Optional adapters injected by tests or the local development host.

    The default repository is in-memory; the file-backed store remains the
    local-development option while ADR-004 is Proposed. No provider client is
    constructed here, so the live ingestion path is never wired accidentally.
    """

    repository: CanonicalRepositoryPort | None = None
    ingestor: IngestorPort | None = None
