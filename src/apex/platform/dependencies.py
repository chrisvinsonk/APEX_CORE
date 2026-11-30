"""Explicit application dependencies for isolated API instances."""

from __future__ import annotations

from dataclasses import dataclass

from apex.data_platform.persistence import CanonicalRepositoryPort
from apex.knowledge.contracts import DocumentRepositoryPort, EmbeddingPort, VectorStorePort
from apex.platform.jobs import IngestorPort
from apex.platform.observability import MetricsRegistry
from apex.strategy_simulator.contracts import (
    StrategyRunRepositoryPort,
    StrategyScenarioRepositoryPort,
)


@dataclass(frozen=True, slots=True)
class ApiDependencies:
    """Optional adapters injected by tests or the local development host.

    The default repositories and vector store are in-memory; file-backed stores,
    Qdrant and strategy stores are local-development/injected options while
    ADR-004 is Proposed.
    No provider, vector-service or LLM client is constructed here, so no live
    external path is wired accidentally.
    """

    repository: CanonicalRepositoryPort | None = None
    ingestor: IngestorPort | None = None
    document_repository: DocumentRepositoryPort | None = None
    vector_store: VectorStorePort | None = None
    embedding: EmbeddingPort | None = None
    strategy_scenario_repository: StrategyScenarioRepositoryPort | None = None
    strategy_run_repository: StrategyRunRepositoryPort | None = None
    metrics: MetricsRegistry | None = None
