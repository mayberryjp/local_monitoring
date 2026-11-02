"""Tests for the Sando stale-allow purge action."""

from __future__ import annotations

import json
from typing import Any

import pytest
import requests
from pydantic import ValidationError
from webtest import TestApp

from local_monitoring.config import Settings, settings
from local_monitoring.domain import sando


@pytest.fixture(autouse=True)
def configure_sando(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "sando_api_base_url", "http://sando:8044/")


@pytest.mark.parametrize("deleted_count", [0, 4])
@pytest.mark.parametrize("read_timeout", [120.0, 300.0])
def test_purge_calls_sando_stale_route(
    client: TestApp, monkeypatch: pytest.MonkeyPatch, deleted_count: int, read_timeout: float
) -> None:
    monkeypatch.setattr(settings, "http_timeout_seconds", 10.0)
    monkeypatch.setattr(settings, "sando_timeout_seconds", read_timeout)
    calls: list[str] = []

    def upstream(url: str, *, timeout: tuple[float, float]) -> requests.Response:
        assert timeout == (10.0, read_timeout)
        calls.append(url)
        response = requests.Response()
        response.status_code = 200
        response._content = json.dumps({
            "message": "Stale ignorelist entries deleted successfully",
            "deleted_count": deleted_count,
        }).encode()
        return response

    monkeypatch.setattr(sando.requests, "delete", upstream)
    result = client.post("/actions/purge-stale-allows").json
    assert calls == ["http://sando:8044/api/ignorelist/stale"]
    assert result == {
        "status": "ok",
        "message": f"Sando: {deleted_count} allows with last activity over 30 days ago purged",
        "deleted_count": deleted_count,
    }


def test_sando_timeout_default_and_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SANDO_TIMEOUT_SECONDS", raising=False)
    assert Settings().sando_timeout_seconds == 120.0
    monkeypatch.setenv("SANDO_TIMEOUT_SECONDS", "240")
    assert Settings().sando_timeout_seconds == 240.0


@pytest.mark.parametrize("value", ["0", "-1", "nan", "inf", "invalid"])
def test_sando_timeout_rejects_invalid_values(
    monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    monkeypatch.setenv("SANDO_TIMEOUT_SECONDS", value)
    with pytest.raises(ValidationError, match="SANDO_TIMEOUT_SECONDS"):
        Settings()


@pytest.mark.parametrize(
    ("status", "body"),
    [
        (500, b'{"error":"Failed to delete stale ignorelist entries"}'),
        (404, b"not found"),
        (200, b"not JSON"),
        (200, b"[]"),
        (200, b"{}"),
        (200, b'{"deleted_count":true}'),
        (200, b'{"deleted_count":-1}'),
        (200, b'{"deleted_count":"4"}'),
        (200, b'{"deleted_count":0,"error":"failed"}'),
    ],
)
def test_purge_rejects_invalid_upstream_responses(
    client: TestApp, monkeypatch: pytest.MonkeyPatch, status: int, body: bytes
) -> None:
    response = requests.Response()
    response.status_code = status
    response._content = body
    monkeypatch.setattr(sando.requests, "delete", lambda *args, **kwargs: response)
    result = client.post("/actions/purge-stale-allows", status=503).json
    assert result["status"] == "error"
    assert result["code"] == "upstream_error"


def test_purge_unreachable(client: TestApp, monkeypatch: pytest.MonkeyPatch) -> None:
    def unreachable(*args: Any, **kwargs: Any) -> requests.Response:
        raise requests.Timeout("timed out")

    monkeypatch.setattr(sando.requests, "delete", unreachable)
    result = client.post("/actions/purge-stale-allows", status=503).json
    assert result["code"] == "upstream_unreachable"
    assert result["detail"] == "timed out"


def test_purge_unconfigured(client: TestApp, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "sando_api_base_url", "")
    result = client.post("/actions/purge-stale-allows", status=503).json
    assert result["code"] == "not_configured"
    assert "SANDO_API_BASE_URL" in result["error"]


def test_purge_requires_post(client: TestApp) -> None:
    client.get("/actions/purge-stale-allows", status=405)
