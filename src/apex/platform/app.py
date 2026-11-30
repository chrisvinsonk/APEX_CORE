"""FastAPI application factory for the APEX modular monolith."""

from fastapi import FastAPI

from apex import __version__
from apex.data_platform.persistence import InMemoryCanonicalRepository
from apex.platform.api.catalog import create_catalog_router
from apex.platform.api.comparisons import create_comparison_router
from apex.platform.api.errors import install_error_handlers
from apex.platform.api.ingestions import create_ingestion_router
from apex.platform.config import APP_NAME, get_settings
from apex.platform.dependencies import ApiDependencies
from apex.platform.health import create_health_router
from apex.platform.jobs import IngestionJobService
from apex.platform.logging import CorrelationIdMiddleware, configure_logging
from apex.platform.services.catalog import CatalogService
from apex.platform.services.comparisons import ComparisonService


def create_app(dependencies: ApiDependencies | None = None) -> FastAPI:
    """Create an isolated FastAPI application instance.

    Domain routers are attached through versioned application services. The
    default instance has an in-memory canonical repository and no provider
    client, so ingestion returns a stable SOURCE_UNAVAILABLE error until an
    ingestor is injected.
    """
    instance = FastAPI(title=APP_NAME, version=__version__)
    settings = get_settings()
    instance.state.settings = settings
    instance.state.api_dependencies = dependencies or ApiDependencies()
    configure_logging(settings)
    install_error_handlers(instance)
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

    instance.include_router(create_catalog_router(CatalogService(repository)))
    instance.include_router(create_ingestion_router(instance.state.ingestion_jobs))
    instance.include_router(create_comparison_router(instance.state.comparison_service))
    return instance


app = create_app()
