"""Talks to Home Assistant Core through the Supervisor proxy."""

from __future__ import annotations

import json
import os

import aiohttp

from .config_writer import SUPPORTED_DOMAINS

CORE_API = os.environ.get("HA_API_URL", "http://supervisor/core/api")
CORE_WS = os.environ.get("HA_WS_URL", "ws://supervisor/core/websocket")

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
        self._token = token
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

    async def ws_commands(self, commands: list[dict]) -> list:
        """Run websocket commands on one connection; returns each result (None if it failed)."""
        results: list = []
        async with self._session.ws_connect(CORE_WS) as ws:
            msg = await ws.receive_json()
            if msg.get("type") == "auth_required":
                await ws.send_json({"type": "auth", "access_token": self._token})
                msg = await ws.receive_json()
            if msg.get("type") != "auth_ok":
                raise HAError("Websocket-inloggningen mot Home Assistant misslyckades.")
            for i, command in enumerate(commands, start=1):
                await ws.send_json({"id": i, **command})
                while True:
                    reply = await ws.receive_json()
                    if reply.get("id") == i and reply.get("type") == "result":
                        results.append(reply.get("result") if reply.get("success") else None)
                        break
        return results

    async def assist_info(self, entity_ids: list[str]) -> tuple[dict, dict]:
        """Aliases from the entity registry and which entities are exposed to Assist (Voice PE)."""
        try:
            entries, exposed = await self.ws_commands(
                [
                    {"type": "config/entity_registry/get_entries", "entity_ids": entity_ids},
                    {"type": "homeassistant/expose_entity/list"},
                ]
            )
        except (HAError, aiohttp.ClientError, ValueError, TypeError):
            return {}, {}
        aliases = {}
        for entity_id, entry in (entries or {}).items():
            names = [a for a in (entry or {}).get("aliases") or [] if isinstance(a, str) and a.strip()]
            if names:
                aliases[entity_id] = sorted(names)
        assist = {
            entity_id: bool(flags.get("conversation"))
            for entity_id, flags in ((exposed or {}).get("exposed_entities") or {}).items()
        }
        return aliases, assist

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
        aliases, assist = await self.assist_info([e["entity_id"] for e in result])
        for e in result:
            e["ha_aliases"] = aliases.get(e["entity_id"], [])
            e["assist"] = assist.get(e["entity_id"], False)
        return sorted(result, key=lambda e: (e["domain"], e["name"].lower()))

    async def users(self) -> list[dict]:
        """Home Assistant's active, non-system users (the accounts Google can be linked with)."""
        (result,) = await self.ws_commands([{"type": "config/auth/list"}])
        if result is None:
            raise HAError("Home Assistant gav inte ut användarlistan.")
        return [
            u for u in result if u.get("is_active", True) and not u.get("system_generated") and u.get("id")
        ]

    async def check_config(self) -> dict:
        return await self._request("POST", "/config/core/check_config")

    async def call_service(self, domain: str, service: str, data: dict | None = None):
        return await self._request("POST", f"/services/{domain}/{service}", data or {})
