"""FastAPI application factory for the APEX modular monolith."""

from fastapi import FastAPI

from apex import __version__

APP_NAME = "APEX_CORE"


def create_app() -> FastAPI:
    """Create an isolated FastAPI application instance.

    Domain routers are attached by later tasks through versioned application
    interfaces. No provider, persistence or LLM dependency is wired here.
    """
    return FastAPI(title=APP_NAME, version=__version__)


app = create_app()
