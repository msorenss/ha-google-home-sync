from urllib.parse import parse_qs, urlparse

import pytest

from app import google_api as g


def test_new_login_url_has_pkce_and_scopes():
    url, pending = g.new_login("cid")
    q = parse_qs(urlparse(url).query)
    assert q["client_id"] == ["cid"]
    assert q["code_challenge_method"] == ["S256"]
    assert q["state"] == [pending.state]
    assert "https://www.googleapis.com/auth/cloud-platform" in q["scope"][0]


def test_parse_redirect():
    assert g.parse_redirect("http://127.0.0.1:8765/?state=s1&code=abc&scope=x") == ("abc", "s1")
    # Pasted through something that HTML-escaped the address.
    assert g.parse_redirect("http://127.0.0.1:8765/?state=s1&amp;iss=x&amp;code=4/0Ab&amp;scope=e") == ("4/0Ab", "s1")
    assert g.parse_redirect("  rawcode  ") == ("rawcode", "")
    with pytest.raises(g.GoogleError):
        g.parse_redirect("http://127.0.0.1:8765/?error=access_denied&state=s1")
    with pytest.raises(g.GoogleError):
        g.parse_redirect("http://127.0.0.1:8765/?state=s1")
    with pytest.raises(g.GoogleError):
        g.parse_redirect("")


import base64
import json

import aiohttp
from aiohttp import web


async def test_setup_project_against_fake_google(aiohttp_server, monkeypatch):
    seen = []
    key_attempts = {"n": 0}
    sa = f"{g.SERVICE_ACCOUNT_ID}@p1.iam.gserviceaccount.com"
    keys = [f"projects/p1/serviceAccounts/{sa}/keys/old1", f"projects/p1/serviceAccounts/{sa}/keys/old2"]
    policy = {
        "bindings": [
            {"role": g.TOKEN_CREATOR_ROLE, "members": [f"serviceAccount:{sa}"]},
            {"role": "roles/owner", "members": ["user:me@example.com"]},
        ],
        "etag": "e",
    }

    async def batch_enable(request):
        seen.append(("enable", await request.json()))
        return web.json_response({"name": "operations/op1", "done": False})

    async def operation(request):
        return web.json_response({"name": "operations/op1", "done": True})

    async def create_sa(request):
        seen.append(("sa", (await request.json())["accountId"]))
        return web.json_response({"error": {"message": "exists"}}, status=409)

    async def get_policy(request):
        return web.json_response(policy)

    async def set_policy(request):
        seen.append(("policy", (await request.json())["policy"]["bindings"]))
        return web.json_response({})

    async def create_key(request):
        key_attempts["n"] += 1
        if key_attempts["n"] == 1:
            return web.json_response({"error": {"message": "not yet"}}, status=404)
        keys.append(f"projects/p1/serviceAccounts/{sa}/keys/new")
        data = base64.b64encode(json.dumps({"client_email": "sa@p", "private_key": "k"}).encode()).decode()
        return web.json_response({"name": keys[-1], "privateKeyData": data})

    async def list_keys(request):
        assert request.query["keyTypes"] == "USER_MANAGED"
        return web.json_response({"keys": [{"name": k} for k in keys]})

    async def delete_key(request):
        name = request.path.removeprefix("/iam/")
        seen.append(("delete", name.rsplit("/", 1)[1]))
        keys.remove(name)
        return web.json_response({})

    app = web.Application()
    app.router.add_post("/su/projects/p1/services:batchEnable", batch_enable)
    app.router.add_get("/su/operations/op1", operation)
    app.router.add_post("/iam/projects/p1/serviceAccounts", create_sa)
    app.router.add_post("/crm/projects/p1:getIamPolicy", get_policy)
    app.router.add_post("/crm/projects/p1:setIamPolicy", set_policy)
    app.router.add_post("/iam/projects/p1/serviceAccounts/{email}/keys", create_key)
    app.router.add_get("/iam/projects/p1/serviceAccounts/{email}/keys", list_keys)
    app.router.add_delete("/iam/projects/p1/serviceAccounts/{email}/keys/{key}", delete_key)
    srv = await aiohttp_server(app)
    monkeypatch.setattr(g, "SERVICE_USAGE", str(srv.make_url("/su")))
    monkeypatch.setattr(g, "IAM", str(srv.make_url("/iam")))
    monkeypatch.setattr(g, "CRM", str(srv.make_url("/crm")))

    async def no_sleep(_):
        return None

    monkeypatch.setattr("asyncio.sleep", no_sleep)
    async with aiohttp.ClientSession() as session:
        key = await g.GoogleCloud(session, "tok").setup_project("p1")
    assert key == {"client_email": "sa@p", "private_key": "k"}  # no internal fields leak into the saved key
    assert seen[0] == ("enable", {"serviceIds": g.REQUIRED_APIS})
    assert seen[1] == ("sa", g.SERVICE_ACCOUNT_ID)
    assert key_attempts["n"] == 2
    # Old keys are deleted, the new one is kept.
    assert ("delete", "old1") in seen and ("delete", "old2") in seen
    assert keys == [f"projects/p1/serviceAccounts/{sa}/keys/new"]
    # The project-wide Token Creator role from earlier versions is removed; other roles stay.
    assert seen[-1] == ("policy", [{"role": "roles/owner", "members": ["user:me@example.com"]}])


async def test_cleanup_failures_do_not_break_setup(aiohttp_server, monkeypatch):
    async def ok_done(request):
        return web.json_response({"done": True})

    async def create_sa(request):
        return web.json_response({})

    async def forbidden(request):
        return web.json_response({"error": {"message": "denied"}}, status=403)

    async def create_key(request):
        data = base64.b64encode(json.dumps({"client_email": "sa@p", "private_key": "k"}).encode()).decode()
        return web.json_response({"name": "projects/p1/serviceAccounts/x/keys/new", "privateKeyData": data})

    app = web.Application()
    app.router.add_post("/su/projects/p1/services:batchEnable", ok_done)
    app.router.add_post("/iam/projects/p1/serviceAccounts", create_sa)
    app.router.add_post("/iam/projects/p1/serviceAccounts/{email}/keys", create_key)
    app.router.add_get("/iam/projects/p1/serviceAccounts/{email}/keys", forbidden)
    app.router.add_post("/crm/projects/p1:getIamPolicy", forbidden)
    srv = await aiohttp_server(app)
    monkeypatch.setattr(g, "SERVICE_USAGE", str(srv.make_url("/su")))
    monkeypatch.setattr(g, "IAM", str(srv.make_url("/iam")))
    monkeypatch.setattr(g, "CRM", str(srv.make_url("/crm")))
    async with aiohttp.ClientSession() as session:
        key = await g.GoogleCloud(session, "tok").setup_project("p1")
    assert key == {"client_email": "sa@p", "private_key": "k"}


async def test_google_error_message_is_readable(aiohttp_server):
    async def denied(request):
        return web.json_response({"error": {"message": "Permission denied on project"}}, status=403)

    app = web.Application()
    app.router.add_get("/me", denied)
    srv = await aiohttp_server(app)
    async with aiohttp.ClientSession() as session:
        with pytest.raises(g.GoogleError, match="403: Permission denied on project"):
            await g.GoogleCloud(session, "tok")._call("GET", str(srv.make_url("/me")))
