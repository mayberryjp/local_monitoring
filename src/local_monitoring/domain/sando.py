"""Purge stale Sando allow entries."""

from __future__ import annotations

from typing import Any

import requests

from local_monitoring.config import settings
from local_monitoring.domain.errors import CheckError


def purge_stale_allows() -> dict[str, Any]:
    if not settings.sando_api_base_url:
        raise CheckError("not_configured", "Sando is not configured; set SANDO_API_BASE_URL")
    url = f"{settings.sando_api_base_url.rstrip('/')}/api/ignorelist/stale"
    try:
        resp = requests.delete(
            url, timeout=(settings.http_timeout_seconds, settings.sando_timeout_seconds)
        )
    except requests.RequestException as exc:
        raise CheckError("upstream_unreachable", "Sando request failed", str(exc)) from exc
    if resp.status_code != 200:
        raise CheckError("upstream_error", f"Sando purge returned HTTP {resp.status_code}")
    try:
        data = resp.json()
    except ValueError as exc:
        raise CheckError("upstream_error", "Sando returned invalid JSON", str(exc)) from exc
    deleted_count = data.get("deleted_count") if isinstance(data, dict) else None
    if (
        not isinstance(data, dict)
        or "error" in data
        or type(deleted_count) is not int
        or deleted_count < 0
    ):
        raise CheckError("upstream_error", "Sando purge returned an invalid response")
    return {
        "message": f"Sando: {deleted_count} allows with last activity over 30 days ago purged",
        "deleted_count": deleted_count,
    }
