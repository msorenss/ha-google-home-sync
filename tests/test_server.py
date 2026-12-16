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
    check_result = {"result": "valid", "errors": None}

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
        return web.json_response(check_result)

    async def service(request):
        calls.append(f"{request.match_info['d']}.{request.match_info['s']}")
        body = await request.json()
        if body:
            calls.append(body)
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
            elif cmd["type"] == "config/auth/list":
                result = [
                    {"id": "marcus-id", "name": "Marcus", "is_active": True, "system_generated": False},
                    {"id": "guest-id", "name": "Gäst", "is_active": True, "system_generated": False},
                    {"id": "super-id", "name": "Supervisor", "is_active": True, "system_generated": True},
                ]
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
    srv.check_result = check_result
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
    c.check_result = srv.check_result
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
    assert "Taklampan" not in written  # Home Assistant sends its own aliases to Google itself

    # After the restart Home Assistant has loaded google_assistant: apply reloads and syncs.
    client.components["list"].append("google_assistant")
    res = await (await client.post("/api/apply", json={})).json()
    assert res == {"ok": True, "restart_required": False, "synced": False}  # nobody linked yet
    assert client.calls == ["google_assistant.reload"]  # reload syncs linked users by itself
    link(client, "user-1")
    res = await (await client.post("/api/apply", json={})).json()
    assert res["synced"] is True


def link(client, *users):
    storage = client.config_dir / ".storage"
    storage.mkdir(exist_ok=True)
    data = {u: {"local_webhook_id": "w"} for u in users}
    (storage / "google_assistant").write_text(json.dumps({"version": 1, "data": {"agent_user_ids": data}}))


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


async def test_rejected_config_is_rolled_back(client):
    key = {"project_id": "proj-1", "client_email": "sa@proj-1.iam.gserviceaccount.com", "private_key": "k"}
    await client.post("/api/key", json={"key": key})
    main = client.config_dir / "configuration.yaml"
    before = main.read_text()
    client.check_result.update({"result": "invalid", "errors": "bad"})
    resp = await client.post("/api/apply", json={})
    assert resp.status == 400
    assert "inget ändrades" in (await resp.json())["error"]
    assert main.read_text() == before
    assert not (client.config_dir / "google_home_sync" / "google_assistant.yaml").exists()

    # A working config stays when a later change is rejected.
    client.check_result.update({"result": "valid", "errors": None})
    await client.post("/api/settings", json={"domains": ["light"]})
    assert (await client.post("/api/apply", json={})).status == 200
    written = (client.config_dir / "google_home_sync" / "google_assistant.yaml").read_text()
    client.check_result.update({"result": "invalid", "errors": "bad"})
    await client.post("/api/settings", json={"domains": ["switch"]})
    assert (await client.post("/api/apply", json={})).status == 400
    assert (client.config_dir / "google_home_sync" / "google_assistant.yaml").read_text() == written
    assert main.read_text().count("google_assistant: !include") == 1


async def test_apply_reports_conflict_in_package(client):
    await client.post("/api/key", json={"key": {"project_id": "p", "client_email": "a", "private_key": "k"}})
    (client.config_dir / "packages").mkdir()
    (client.config_dir / "packages" / "ga.yaml").write_text("google_assistant:\n  project_id: x\n")
    resp = await client.post("/api/apply", json={})
    assert resp.status == 400
    assert "packages/ga.yaml:1" in (await resp.json())["error"]
    assert "google_assistant" not in (client.config_dir / "configuration.yaml").read_text()


async def test_oauth_client_entered_in_app(client, monkeypatch):
    monkeypatch.setattr(st, "options", lambda: {"google_oauth_client_id": "old.apps.googleusercontent.com", "google_oauth_client_secret": "s"})
    assert (await (await client.get("/api/status")).json())["oauth_client_id"] == "old.apps.googleusercontent.com"
    bad = await client.post("/api/google/client", json={"client_id": "nope", "client_secret": "x"})
    assert bad.status == 400
    ok = await client.post("/api/google/client", json={"client_id": " 123-abc.apps.googleusercontent.com ", "client_secret": "GOCSPX-x"})
    assert ok.status == 200
    status = await (await client.get("/api/status")).json()
    assert status["oauth_configured"] is True
    assert status["oauth_client_id"] == "123-abc.apps.googleusercontent.com"
    assert "GOCSPX" not in json.dumps(status)  # the secret never goes back to the browser
    url = (await (await client.post("/api/google/login", json={})).json())["url"]
    assert "client_id=123-abc.apps.googleusercontent.com" in url


async def test_google_linked_status(client):
    assert (await (await client.get("/api/status")).json())["google_linked"] is False
    link(client)
    assert (await (await client.get("/api/status")).json())["google_linked"] is False
    link(client, "u1")
    assert (await (await client.get("/api/status")).json())["google_linked"] is True


async def test_apply_without_google_link_still_saves(client):
    await client.post("/api/key", json={"key": {"project_id": "p", "client_email": "a", "private_key": "k"}})
    await client.post("/api/apply", json={})
    client.components["list"].append("google_assistant")
    res = await (await client.post("/api/apply", json={})).json()
    assert res["ok"] is True and res["restart_required"] is False


async def test_sync_now_names_each_linked_user(client):
    resp = await client.post("/api/sync", json={})
    assert resp.status == 400 and "inte inläst" in (await resp.json())["error"]
    client.components["list"].append("google_assistant")
    resp = await client.post("/api/sync", json={})
    assert resp.status == 400 and "länkat" in (await resp.json())["error"]
    link(client, "u1", "u2")
    assert (await client.post("/api/sync", json={})).status == 200
    assert client.calls == [
        "google_assistant.request_sync", {"agent_user_id": "u1"},
        "google_assistant.request_sync", {"agent_user_id": "u2"},
    ]


async def test_status_lists_google_to_ha_components(client):
    client.components["list"].extend(["matter", "nest.sensor"])
    status = await (await client.get("/api/status")).json()
    assert status["components"] == {"nest": True, "matter": True, "google_assistant_sdk": False}


async def test_google_devices_from_homegraph(client, monkeypatch):
    assert (await (await client.get("/api/google/devices")).json()) == {"linked": False, "devices": []}
    link(client, "u1")
    await client.post("/api/key", json={"key": {"project_id": "p", "client_email": "a", "private_key": "k"}})
    seen = {}

    async def fake_token(session, key):
        seen["key"] = key["client_email"]
        return "sa-token"

    async def fake_devices(session, token, user):
        seen["call"] = (token, user)
        return [{"id": "light.kok", "name": "Köket", "nicknames": [], "type": "light", "room": "Kök"}]

    monkeypatch.setattr(server.g, "service_account_token", fake_token)
    monkeypatch.setattr(server.g, "homegraph_devices", fake_devices)
    body = await (await client.get("/api/google/devices")).json()
    assert body["linked"] is True and body["devices"][0]["id"] == "light.kok"
    assert seen == {"key": "a", "call": ("sa-token", "u1")}


async def test_nest_enable_needs_sign_in_then_enables_apis(client, monkeypatch):
    resp = await client.post("/api/nest/enable", json={})
    assert resp.status == 400 and "Logga in" in (await resp.json())["error"]
    client.app["rt"]["google_token"] = "user-token"
    await client.post("/api/key", json={"key": {"project_id": "proj-9", "client_email": "a", "private_key": "k"}})
    seen = {}

    async def fake_enable(self, project_id, apis=None):
        seen["args"] = (project_id, apis)

    monkeypatch.setattr(server.g.GoogleCloud, "enable_apis", fake_enable)
    assert (await (await client.post("/api/nest/enable", json={})).json()) == {"ok": True, "project_id": "proj-9"}
    assert seen["args"] == ("proj-9", server.g.NEST_APIS)


async def test_check_link_finds_link_home_assistant_lost_and_repairs_it(client, monkeypatch):
    resp = await client.post("/api/google/check-link", json={})
    assert resp.status == 400  # no key yet
    await client.post("/api/key", json={"key": {"project_id": "p", "client_email": "a", "private_key": "k"}})
    client.components["list"].append("google_assistant")
    link(client, "old-id")  # Home Assistant remembers a user Google no longer knows
    asked = []

    async def fake_token(session, key):
        return "sa-token"

    async def fake_probe(session, token, user):
        asked.append(user)
        ok = user == "marcus-id"
        return {"sync_status": 200 if ok else 404, "sync_message": "" if ok else "Requested entity was not found.",
                "devices": 1 if ok else None, "request_sync_status": 200 if ok else 404,
                "request_sync_message": "", "linked": ok}

    monkeypatch.setattr(server.g, "service_account_token", fake_token)
    monkeypatch.setattr(server.g, "homegraph_probe", fake_probe)
    body = await (await client.post("/api/google/check-link", json={})).json()
    assert body["details"][0]["sync_message"] == "Requested entity was not found." and body["details"][0]["stored"] is True
    assert asked == ["old-id", "marcus-id", "guest-id"]  # never the Supervisor's system user
    assert body["linked"] == [{"user": "Marcus", "devices": 1, "repaired": True}]
    assert body["stale"] == ["old-id"]
    # Google is asked to sync Marcus again, so Home Assistant records the link itself.
    assert client.calls == ["google_assistant.request_sync", {"agent_user_id": "marcus-id"}]
    status = await (await client.get("/api/status")).json()
    assert status["google_linked"] is True
    # Sync now also covers the user the check found.
    client.calls.clear()
    link(client)
    assert (await client.post("/api/sync", json={})).status == 200
    assert client.calls == ["google_assistant.request_sync", {"agent_user_id": "marcus-id"}]


async def test_check_link_when_nothing_is_linked(client, monkeypatch):
    await client.post("/api/key", json={"key": {"project_id": "p", "client_email": "a", "private_key": "k"}})

    async def fake_token(session, key):
        return "sa-token"

    async def fake_probe(session, token, user):
        return {"sync_status": 404, "sync_message": "x", "devices": None, "request_sync_status": 404,
                "request_sync_message": "x", "linked": False}

    monkeypatch.setattr(server.g, "service_account_token", fake_token)
    monkeypatch.setattr(server.g, "homegraph_probe", fake_probe)
    body = await (await client.post("/api/google/check-link", json={})).json()
    assert body["linked"] == [] and body["checked_users"] == 2 and body["project_id"] == "p"
    assert (await (await client.get("/api/status")).json())["google_linked"] is False


async def test_sync_interval_is_saved_and_validated(client):
    status = await (await client.get("/api/status")).json()
    assert status["settings"]["sync_interval"] == 0 and 60 in status["sync_intervals"]
    assert (await client.post("/api/settings", json={"sync_interval": 7})).status == 400
    assert (await client.post("/api/settings", json={"sync_interval": 60})).status == 200
    assert (await (await client.get("/api/status")).json())["settings"]["sync_interval"] == 60


async def test_auto_sync_runs_once_per_interval(client):
    app = client.server.app
    assert await server.auto_sync_once(app, now=0) is False  # off by default
    await client.post("/api/settings", json={"sync_interval": 15})
    start = app["rt"]["last_auto_sync"]
    assert await server.auto_sync_once(app, now=start + 14 * 60) is False
    assert await server.auto_sync_once(app, now=start + 15 * 60) is True
    assert app["rt"]["auto_sync"]["ok"] is False  # google_assistant not loaded yet
    assert client.calls == []

    client.components["list"].append("google_assistant")
    link(client, "u1")
    assert await server.auto_sync_once(app, now=start + 29 * 60) is False
    assert await server.auto_sync_once(app, now=start + 30 * 60) is True
    assert app["rt"]["auto_sync"] == {"time": start + 30 * 60, "ok": True, "message": ""}
    assert client.calls == ["google_assistant.request_sync", {"agent_user_id": "u1"}]
    status = await (await client.get("/api/status")).json()
    assert status["auto_sync"]["ok"] is True
