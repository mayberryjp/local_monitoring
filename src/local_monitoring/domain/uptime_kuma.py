"""Reduce an Uptime Kuma status page to a simple up/down counter."""

from __future__ import annotations

from typing import Any
from urllib.parse import urlparse

import requests

from local_monitoring.config import settings
from local_monitoring.domain import uptime_kuma_v2
from local_monitoring.domain.errors import CheckError


def status_page_slug(value: str) -> str:
    """Accept either a Kuma status-page slug or its full `/status/<slug>` URL."""
    configured = value.strip()
    parsed = urlparse(configured)
    if parsed.scheme and parsed.netloc:
        parts = [part for part in parsed.path.split("/") if part]
        if len(parts) >= 2 and parts[-2] == "status":
            return parts[-1]
        return parts[-1] if parts else ""
    parts = [part for part in configured.split("/") if part]
    if len(parts) >= 2 and parts[-2] == "status":
        return parts[-1]
    return parts[-1] if parts else ""


def _fetch_monitor_names(base_url: str, slug: str) -> dict[str, str]:
    """Map monitor id -> name from the status-page config; empty on any failure."""
    try:
        resp = requests.get(
            f"{base_url}/api/status-page/{slug}",
            timeout=settings.http_timeout_seconds,
        )
        if resp.status_code != 200:
            return {}
        groups = resp.json().get("publicGroupList") or []
    except (requests.RequestException, ValueError):
        return {}
    names: dict[str, str] = {}
    for group in groups:
        for monitor in group.get("monitorList") or []:
            monitor_id, name = monitor.get("id"), monitor.get("name")
            if monitor_id is not None and name:
                names[str(monitor_id)] = name
    return names


def collect() -> dict[str, Any]:
    if not settings.uptime_kuma_base_url or not settings.uptime_kuma_slug:
        raise CheckError("not_configured", "uptime-kuma is not configured")

    base_url = settings.uptime_kuma_base_url.rstrip("/")
    slug = status_page_slug(settings.uptime_kuma_slug)
    if not slug:
        raise CheckError("not_configured", "uptime-kuma status-page slug is invalid")
    url = f"{base_url}/api/status-page/heartbeat/{slug}"
    try:
        resp = requests.get(url, timeout=settings.http_timeout_seconds)
    except requests.RequestException as exc:
        raise CheckError("upstream_unreachable", "uptime-kuma request failed", str(exc)) from exc
    if resp.status_code != 200:
        raise CheckError("upstream_error", f"uptime-kuma returned HTTP {resp.status_code}")

    try:
        payload = resp.json()
    except ValueError as exc:
        raise CheckError("upstream_error", "uptime-kuma returned invalid JSON", str(exc)) from exc
    if not isinstance(payload, dict):
        raise CheckError("upstream_error", "uptime-kuma returned an unexpected response")

    heartbeats = payload.get("heartbeatList") or {}
    if not isinstance(heartbeats, dict):
        raise CheckError("upstream_error", "uptime-kuma returned an invalid heartbeat list")
    up = 0
    total = 0
    down_ids: list[str] = []
    for monitor_id, beats in heartbeats.items():
        if not beats:
            continue
        total += 1
        # Uptime Kuma status: 1 = up, everything else (0/2/3) is not up.
        if beats[-1].get("status") == 1:
            up += 1
        else:
            down_ids.append(monitor_id)

    # Resolve ids to names only when something is down; fall back to the id.
    names = _fetch_monitor_names(base_url, slug) if down_ids else {}
    down_monitors = [names.get(mid, mid) for mid in down_ids]
    return {
        "up": up,
        "down": total - up,
        "total": total,
        "down_monitors": down_monitors,
        "down_monitor_details": [
            {"id": mid, "name": names.get(mid, mid)} for mid in down_ids
        ],
    }


def delete_down_monitor(monitor_id: int) -> dict[str, Any]:
    """Recheck the status page before deleting a selected down monitor by ID."""
    if not settings.uptime_kuma_v2_api_base_url:
        raise CheckError("not_configured", "uptime-kuma-v2-api is not configured")

    down = collect()["down_monitor_details"]
    match = next((monitor for monitor in down if monitor["id"] == str(monitor_id)), None)
    if match is None:
        raise CheckError("not_found", f"monitor {monitor_id} is not currently down on the status page")

    uptime_kuma_v2.delete_monitor(monitor_id)
    return {"deleted": match["name"], "monitor_id": monitor_id}
