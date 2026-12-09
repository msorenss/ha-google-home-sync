import json

import pytest
from aiohttp import web

from app import ha as ha_mod
from app import server
from app import state as st


@pytest.fixture
async def fake_ha(aiohttp_server):
    calls = []
    components = {"list": ["http"]}

    async def config(request):
        return web.json_response({"external_url": "https://x.duckdns.org:8123/", "components": components["list"]})

    async def states(request):
        return web.json_response([
            {"entity_id": "light.kok", "attributes": {"friendly_name": "Köket"}},
            {"entity_id": "zone.home", "attributes": {}},
            {"entity_id": "switch.kaffe", "attributes": {"friendly_name": "Kaffe"}},
        ])

    async def template(request):
        return web.Response(text=json.dumps({"light.kok": "Kök"}))

    async def check(request):
        return web.json_response({"result": "valid", "errors": None})

    async def service(request):
        calls.append(f"{request.match_info['d']}.{request.match_info['s']}")
        return web.json_response([])

    async def websocket(request):
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        await ws.send_json({"type": "auth_required"})
        auth = await ws.receive_json()
        await ws.send_json({"type": "auth_ok" if auth.get("access_token") == "tok" else "auth_invalid"})
        async for msg in ws:
            cmd = msg.json()
            if cmd["type"] == "config/entity_registry/get_entries":
                result = {eid: {"aliases": ["Taklampan"] if eid == "light.kok" else []} for eid in cmd["entity_ids"]}
            elif cmd["type"] == "homeassistant/expose_entity/list":
                result = {"exposed_entities": {"light.kok": {"conversation": True}, "switch.kaffe": {"conversation": False}}}
            else:
                result = None
            await ws.send_json({"id": cmd["id"], "type": "result", "success": result is not None, "result": result})
        return ws

    app = web.Application()
    app.router.add_get("/api/websocket", websocket)
    app.router.add_get("/api/config", config)
    app.router.add_get("/api/states", states)
    app.router.add_post("/api/template", template)
    app.router.add_post("/api/config/core/check_config", check)
    app.router.add_post("/api/services/{d}/{s}", service)
    srv = await aiohttp_server(app)
    return srv, calls, components


@pytest.fixture
async def client(aiohttp_client, fake_ha, tmp_path, monkeypatch):
    srv, calls, components = fake_ha
    monkeypatch.setattr(ha_mod, "CORE_API", str(srv.make_url("/api")))
    monkeypatch.setattr(ha_mod, "CORE_WS", str(srv.make_url("/api/websocket")))
    monkeypatch.setenv("SUPERVISOR_TOKEN", "tok")
    monkeypatch.setattr(server, "CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setattr(server, "ALLOW_ANY_CLIENT", True)
    monkeypatch.setattr(st, "DATA_DIR", str(tmp_path / "data"))
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "configuration.yaml").write_text("default_config:\n")
    c = await aiohttp_client(server.make_app())
    c.calls, c.components, c.config_dir = calls, components, tmp_path / "config"
    return c


async def test_status_and_entities(client):
    status = await (await client.get("/api/status")).json()
    assert status["external_url"] == "https://x.duckdns.org:8123"
    assert status["has_key"] is False
    assert status["oauth_configured"] is False
    ents = (await (await client.get("/api/entities")).json())["entities"]
    assert [e["entity_id"] for e in ents] == ["light.kok", "switch.kaffe"]
    assert ents[0]["area"] == "Kök"
    assert ents[0]["ha_aliases"] == ["Taklampan"] and ents[0]["assist"] is True
    assert ents[1]["ha_aliases"] == [] and ents[1]["assist"] is False


async def test_login_without_oauth_client_is_explained(client):
    resp = await client.post("/api/google/login", json={})
    assert resp.status == 400
    assert "OAuth" in (await resp.json())["error"]


async def test_full_apply_flow(client):
    resp = await client.post("/api/apply", json={})
    assert resp.status == 400  # no project yet

    key = {"project_id": "proj-1", "client_email": "sa@proj-1.iam.gserviceaccount.com", "private_key": "k"}
    assert (await (await client.post("/api/key", json={"key": key})).json())["project_id"] == "proj-1"

    await client.post("/api/settings", json={"domains": ["light"], "entities": {"switch.kaffe": {"expose": True, "aliases": ["Kaffet"]}}})
    res = await (await client.post("/api/apply", json={})).json()
    assert res == {"ok": True, "restart_required": True}
    assert "google_assistant: !include google_home_sync/google_assistant.yaml" in (client.config_dir / "configuration.yaml").read_text()
    written = (client.config_dir / "google_home_sync" / "google_assistant.yaml").read_text()
    assert "project_id: proj-1" in written and "Kaffet" in written
    assert "Taklampan" in written  # alias from Home Assistant, as Assist uses it

    # After the restart Home Assistant has loaded google_assistant: apply reloads and syncs.
    client.components["list"].append("google_assistant")
    res = await (await client.post("/api/apply", json={})).json()
    assert res == {"ok": True, "restart_required": False, "synced": True}
    assert client.calls == ["google_assistant.reload", "google_assistant.request_sync"]


async def test_only_ingress_allowed(client, monkeypatch):
    monkeypatch.setattr(server, "ALLOW_ANY_CLIENT", False)
    assert (await client.get("/api/status")).status == 403


@pytest.mark.parametrize("path", ["/", "/api//status", "/api/status/"])
async def test_ingress_paths_with_extra_slashes(client, path):
    assert (await client.get(path)).status == 200


def test_normalize_path():
    assert server.normalize_path("////") == "/"
    assert server.normalize_path("//api//status/") == "/api/status"


async def test_finish_matches_any_recent_login_by_state(client, monkeypatch):
    monkeypatch.setattr(st, "options", lambda: {"google_oauth_client_id": "cid", "google_oauth_client_secret": "sec"})
    first = (await (await client.post("/api/google/login", json={})).json())["url"]
    await client.post("/api/google/login", json={})  # user pressed the button again
    from urllib.parse import parse_qs, urlparse

    state1 = parse_qs(urlparse(first).query)["state"][0]
    seen = {}

    async def fake_exchange(session, cid, secret, code, verifier):
        seen["code"] = code
        raise server.g.GoogleError("invalid_grant")

    monkeypatch.setattr(server.g, "exchange_code", fake_exchange)
    resp = await client.post("/api/google/finish", json={"redirect": f"http://127.0.0.1:8765/?state={state1}&amp;code=c1"})
    body = await resp.json()
    assert seen["code"] == "c1"  # the older login was still accepted
    assert "en gång" in body["error"]


async def test_key_is_restored_from_app_copy(client):
    key = {"project_id": "p", "client_email": "sa@p", "private_key": "k"}
    await client.post("/api/key", json={"key": key})
    (client.config_dir / "google_home_sync" / "service_account.json").unlink()
    status = await (await client.get("/api/status")).json()
    assert status["has_key"] is True
    assert (client.config_dir / "google_home_sync" / "service_account.json").exists()


async def test_apply_refuses_without_configuration_yaml(client):
    await client.post("/api/key", json={"key": {"project_id": "p", "client_email": "a", "private_key": "k"}})
    (client.config_dir / "configuration.yaml").unlink()
    resp = await client.post("/api/apply", json={})
    assert resp.status == 400
    assert "configuration.yaml" in (await resp.json())["error"]
    assert not (client.config_dir / "configuration.yaml").exists()
