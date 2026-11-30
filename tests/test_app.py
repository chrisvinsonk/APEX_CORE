"""Tests for the minimal backend package created by FOUND-002."""

from fastapi import FastAPI

from apex import __version__
from apex.platform.app import APP_NAME, app, create_app


def test_factory_returns_independent_fastapi_instances() -> None:
    first = create_app()
    second = create_app()
    assert isinstance(first, FastAPI)
    assert first is not second


def test_factory_sets_application_metadata() -> None:
    instance = create_app()
    assert instance.title == APP_NAME
    assert instance.version == __version__


def test_module_level_app_is_usable_by_an_asgi_server() -> None:
    assert isinstance(app, FastAPI)
    assert app.title == APP_NAME
