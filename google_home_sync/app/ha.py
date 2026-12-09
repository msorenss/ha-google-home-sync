"""Talks to Home Assistant Core through the Supervisor proxy."""

from __future__ import annotations

import json
import os

import aiohttp

from .config_writer import SUPPORTED_DOMAINS

CORE_API = os.environ.get("HA_API_URL", "http://supervisor/core/api")

# One template call gives every supported entity with its area, instead of a websocket session.
_AREAS_TEMPLATE = (
    "{% set ns = namespace(out={}) %}"
    "{% for s in states %}"
    "{% set a = area_name(s.entity_id) %}"
    "{% if a %}{% set ns.out = dict(ns.out, **{s.entity_id: a}) %}{% endif %}"
    "{% endfor %}"
    "{{ ns.out | tojson }}"
)


class HAError(Exception):
    pass


class HomeAssistant:
    def __init__(self, session: aiohttp.ClientSession, token: str | None = None):
        self._session = session
        token = token or os.environ.get("SUPERVISOR_TOKEN", "")
        self._headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}

    async def _request(self, method: str, path: str, payload=None):
        async with self._session.request(method, f"{CORE_API}{path}", json=payload, headers=self._headers) as resp:
            text = await resp.text()
            if resp.status >= 400:
                raise HAError(f"Home Assistant svarade {resp.status} på {path}: {text[:200]}")
            try:
                return json.loads(text) if text else None
            except json.JSONDecodeError:
                return text

    async def config(self) -> dict:
        return await self._request("GET", "/config")

    async def ga_loaded(self) -> bool:
        cfg = await self.config()
        return "google_assistant" in cfg.get("components", [])

    async def external_url(self) -> str:
        cfg = await self.config()
        return (cfg.get("external_url") or "").rstrip("/")

    async def entities(self) -> list[dict]:
        states = await self._request("GET", "/states")
        try:
            areas = await self._request("POST", "/template", {"template": _AREAS_TEMPLATE})
            areas = json.loads(areas) if isinstance(areas, str) else (areas or {})
        except (HAError, json.JSONDecodeError):
            areas = {}
        result = []
        for s in states:
            entity_id = s["entity_id"]
            domain = entity_id.split(".", 1)[0]
            if domain not in SUPPORTED_DOMAINS:
                continue
            result.append(
                {
                    "entity_id": entity_id,
                    "domain": domain,
                    "name": s.get("attributes", {}).get("friendly_name") or entity_id,
                    "area": areas.get(entity_id, ""),
                }
            )
        return sorted(result, key=lambda e: (e["domain"], e["name"].lower()))

    async def check_config(self) -> dict:
        return await self._request("POST", "/config/core/check_config")

    async def call_service(self, domain: str, service: str, data: dict | None = None):
        return await self._request("POST", f"/services/{domain}/{service}", data or {})
