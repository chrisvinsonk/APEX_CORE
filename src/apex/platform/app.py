"""FastAPI application factory for the APEX modular monolith."""

from fastapi import FastAPI

from apex import __version__
from apex.data_platform.persistence import InMemoryCanonicalRepository
from apex.knowledge.chunking import ChunkConfig
from apex.knowledge.documents import DocumentIngestionService, InMemoryDocumentRepository
from apex.knowledge.embeddings import HashEmbedding
from apex.knowledge.pipeline import KnowledgeIndexService, KnowledgeRetrievalService
from apex.knowledge.vector import InMemoryVectorStore
from apex.platform.api.catalog import create_catalog_router
from apex.platform.api.comparisons import create_comparison_router
from apex.platform.api.errors import install_error_handlers
from apex.platform.api.ingestions import create_ingestion_router
from apex.platform.api.knowledge import create_knowledge_router
from apex.platform.api.race_engineer import create_race_engineer_router
from apex.platform.api.reports import create_report_router
from apex.platform.api.strategy import create_strategy_router
from apex.platform.auth import AuthMiddleware
from apex.platform.config import APP_NAME, get_settings
from apex.platform.dependencies import ApiDependencies
from apex.platform.health import create_health_router
from apex.platform.jobs import IngestionJobService
from apex.platform.logging import CorrelationIdMiddleware, configure_logging
from apex.platform.observability import MetricsMiddleware, MetricsRegistry, metrics_payload
from apex.platform.rate_limit import RateLimitMiddleware
from apex.platform.services.catalog import CatalogService
from apex.platform.services.comparisons import ComparisonService
from apex.platform.services.knowledge import KnowledgeApplicationService
from apex.platform.services.race_engineer import RaceEngineerApplicationService
from apex.platform.services.strategy import StrategyApplicationService


def create_app(dependencies: ApiDependencies | None = None) -> FastAPI:
    """Create an isolated FastAPI application instance.

    Domain routers are attached through versioned application services. The
    default instance has in-memory stores and no provider, vector-service or
    LLM client, so no external path is wired accidentally.
    """
    instance = FastAPI(title=APP_NAME, version=__version__)
    settings = get_settings()
    deps = dependencies or ApiDependencies()
    metrics = deps.metrics if deps.metrics is not None else MetricsRegistry()
    instance.state.settings = settings
    instance.state.api_dependencies = deps
    instance.state.metrics = metrics
    configure_logging(settings)
    install_error_handlers(instance)
    instance.add_middleware(RateLimitMiddleware, settings=settings)
    instance.add_middleware(AuthMiddleware, settings=settings)
    instance.add_middleware(MetricsMiddleware, registry=metrics)
    instance.add_middleware(CorrelationIdMiddleware)
    instance.include_router(create_health_router())

    repository = instance.state.api_dependencies.repository
    if repository is None:
        repository = InMemoryCanonicalRepository()
    instance.state.catalog_repository = repository
    instance.state.comparison_service = ComparisonService(repository)
    ingestor = instance.state.api_dependencies.ingestor
    instance.state.ingestion_jobs = (
        IngestionJobService(ingestor) if ingestor is not None else None
    )

    document_repository = instance.state.api_dependencies.document_repository
    if document_repository is None:
        document_repository = InMemoryDocumentRepository()
    vector_store = instance.state.api_dependencies.vector_store
    if vector_store is None:
        vector_store = InMemoryVectorStore()
    embedding = instance.state.api_dependencies.embedding
    if embedding is None:
        embedding = HashEmbedding(settings.knowledge_embedding_dimensions)
    chunk_config = ChunkConfig(
        max_chars=settings.knowledge_chunk_max_chars,
        overlap_chars=settings.knowledge_chunk_overlap_chars,
    )
    knowledge_service = KnowledgeApplicationService(
        KnowledgeIndexService(
            DocumentIngestionService(document_repository),
            vector_store,
            embedding,
            chunk_config=chunk_config,
        ),
        KnowledgeRetrievalService(vector_store, embedding),
    )
    instance.state.knowledge_service = knowledge_service
    engineer_service = RaceEngineerApplicationService(
        instance.state.comparison_service,
        knowledge_service,
        max_tool_calls=settings.agent_max_tool_calls,
    )
    instance.state.race_engineer_service = engineer_service

    dependencies = instance.state.api_dependencies
    strategy_service = StrategyApplicationService(
        repository,
        scenario_repository=dependencies.strategy_scenario_repository,
        run_repository=dependencies.strategy_run_repository,
        max_candidates=settings.strategy_max_candidates,
    )
    instance.state.strategy_service = strategy_service

    instance.include_router(create_catalog_router(CatalogService(repository)))
    instance.include_router(create_ingestion_router(instance.state.ingestion_jobs))
    instance.include_router(create_comparison_router(instance.state.comparison_service))
    instance.include_router(create_knowledge_router(knowledge_service))
    instance.include_router(create_race_engineer_router(engineer_service))
    instance.include_router(create_strategy_router(strategy_service))
    instance.include_router(
        create_report_router(
            instance.state.comparison_service,
            engineer_service,
            strategy_service,
        )
    )

    @instance.get("/api/v1/ops/metrics", tags=["ops"])
    def get_metrics() -> dict[str, object]:
        if not settings.metrics_enabled:
            from apex.platform.api.errors import ApiError, ErrorCode
            raise ApiError(ErrorCode.NOT_FOUND, "metrics disabled", 404, {})
        return metrics_payload(metrics)

    return instance


app = create_app()
