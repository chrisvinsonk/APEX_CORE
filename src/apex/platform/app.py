"""FastAPI application factory for the APEX modular monolith."""

from fastapi import FastAPI

from apex import __version__
from apex.platform.config import get_settings
from apex.platform.logging import CorrelationIdMiddleware, configure_logging

APP_NAME = "APEX_CORE"


def create_app() -> FastAPI:
    """Create an isolated FastAPI application instance.

    Domain routers are attached by later tasks through versioned application
    interfaces. No provider, persistence or LLM dependency is wired here.
    """
    instance = FastAPI(title=APP_NAME, version=__version__)
    settings = get_settings()
    instance.state.settings = settings
    configure_logging(settings)
    instance.add_middleware(CorrelationIdMiddleware)
    return instance


app = create_app()
