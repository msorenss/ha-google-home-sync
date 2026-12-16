"""Web server behind Home Assistant ingress: setup wizard and entity picker."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time

import aiohttp
from aiohttp import web

from . import config_writer as cw
from . import google_api as g
from . import state as st
from .ha import HAError, HomeAssistant

LOG = logging.getLogger("google_home_sync")
# The Supervisor mounts Home Assistant's config folder at /homeassistant (map type homeassistant_config).
CONFIG_DIR = os.environ.get("HA_CONFIG_DIR", "/homeassistant")
STATIC_DIR = os.path.join(os.path.dirname(__file__), "static")
INGRESS_IP = "172.30.32.2"
ALLOW_ANY_CLIENT = os.environ.get("ALLOW_ANY_CLIENT") == "1"
LOGIN_TTL = 15 * 60
# The choices for automatic sync, in minutes; 0 turns it off.
SYNC_INTERVALS = (0, 15, 30, 60, 180, 360, 720, 1440)
AUTO_SYNC_TICK = 60


def _error(message: str, status: int = 400) -> web.Response:
    return web.json_response({"error": message}, status=status)


@web.middleware
async def ingress_only(request: web.Request, handler):
    # Only Home Assistant's ingress proxy may reach the app; it already checked who is signed in.
    if not ALLOW_ANY_CLIENT and request.remote != INGRESS_IP:
        return web.Response(status=403, text="Open the app from the Home Assistant sidebar.")
    try:
        return await handler(request)
    except (g.GoogleError, HAError, cw.ConfigConflict, ValueError) as err:
        LOG.warning("%s %s failed: %s", request.method, request.path, err)
        return _error(str(err))
    except aiohttp.ClientError as err:
        LOG.warning("%s %s network error: %s", request.method, request.path, err)
        return _error(f"Nätverksfel: {err}", 502)


def _store_key(key: dict) -> None:
    """Save the key in Home Assistant's config folder, and a copy in /data for restoring it."""
    cw.write_service_account(CONFIG_DIR, key)
    cw.write_service_account(st.DATA_DIR, key)


def _has_key() -> bool:
    """True if Home Assistant has the key; restores it from the app's own copy if needed."""
    if cw.has_service_account(CONFIG_DIR):
        return True
    backup = os.path.join(st.DATA_DIR, cw.SUBDIR, cw.KEY_NAME)
    if os.path.isfile(backup) and _config_dir_ok():
        with open(backup, encoding="utf-8") as fh:
            cw.write_service_account(CONFIG_DIR, json.load(fh))
        return True
    return False


def _config_dir_ok() -> bool:
    return os.path.isfile(os.path.join(CONFIG_DIR, "configuration.yaml"))


def _oauth_client() -> tuple[str, str]:
    """The Desktop OAuth client: the one entered in the app, else the Configuration tab's."""
    s = st.load()
    if s.get("oauth_client_id"):
        return s["oauth_client_id"].strip(), (s.get("oauth_client_secret") or "").strip()
    opts = st.options()
    return (opts.get("google_oauth_client_id") or "").strip(), (opts.get("google_oauth_client_secret") or "").strip()


def _stored_agent_users() -> list[str]:
    """The linked users Home Assistant itself has recorded.

    Home Assistant's google_assistant integration stores each linked Google user's agent user id in
    .storage/google_assistant when Google sends a SYNC request, and drops it again if Google ever
    answers 404 to a sync. So it can be empty while the Google Home app still shows the link.
    """
    try:
        with open(os.path.join(CONFIG_DIR, ".storage", "google_assistant"), encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return []
    users = ((data or {}).get("data") or {}).get("agent_user_ids") or {}
    return sorted(users) if isinstance(users, dict) else []


def _linked_agent_users() -> list[str]:
    """Linked users: Home Assistant's record, plus those the link check confirmed with Google."""
    return sorted(set(_stored_agent_users()) | set(st.load().get("linked_agent_users") or []))


def _load_key() -> dict | None:
    for folder in (CONFIG_DIR, st.DATA_DIR):
        try:
            with open(os.path.join(folder, cw.SUBDIR, cw.KEY_NAME), encoding="utf-8") as fh:
                return json.load(fh)
        except (OSError, ValueError):
            continue
    return None


async def _request_sync(ha: HomeAssistant) -> bool:
    """Ask Google to sync every linked user. Returns False if nobody is linked yet.

    The service must name the user: called without agent_user_id it would use the app's own
    Supervisor user, which Google does not know.
    """
    users = _linked_agent_users()
    for user in users:
        await ha.call_service("google_assistant", "request_sync", {"agent_user_id": user})
    return bool(users)


async def index(request: web.Request) -> web.FileResponse:
    return web.FileResponse(os.path.join(STATIC_DIR, "index.html"))


async def status(request: web.Request) -> web.Response:
    app = request.app
    s = st.load()
    ha: HomeAssistant = app["ha"]
    client_id, _ = _oauth_client()
    try:
        cfg = await ha.config()
        external_url = (cfg.get("external_url") or "").rstrip("/")
        components = {c.split(".", 1)[0] for c in cfg.get("components", [])}
    except (HAError, aiohttp.ClientError):
        external_url, components = "", set()
    ga_loaded = "google_assistant" in components
    return web.json_response(
        {
            "external_url": external_url,
            "project_id": s["project_id"],
            "has_key": _has_key(),
            "config_dir_ok": _config_dir_ok(),
            "google_email": s["google_email"],
            "google_signed_in": bool(app["rt"].get("google_token")),
            "oauth_configured": bool(client_id),
            "oauth_client_id": client_id,
            "ga_loaded": ga_loaded,
            "google_linked": bool(_linked_agent_users()),
            "components": {d: d in components for d in ("nest", "matter", "google_assistant_sdk")},
            "settings": {k: s[k] for k in ("domains", "entities", "report_state", "secure_devices_pin", "sync_interval")},
            "supported_domains": cw.SUPPORTED_DOMAINS,
            "sync_intervals": SYNC_INTERVALS,
            "auto_sync": app["rt"].get("auto_sync"),
        }
    )


async def google_client(request: web.Request) -> web.Response:
    """Save the Desktop OAuth client entered in the setup guide."""
    body = await request.json()
    client_id = (body.get("client_id") or "").strip()
    client_secret = (body.get("client_secret") or "").strip()
    if not client_id.endswith(".apps.googleusercontent.com"):
        return _error("Client ID ska sluta på .apps.googleusercontent.com. Kopiera det från OAuth-klienten i Google Cloud Console.")
    if not client_secret:
        return _error("Fyll i Client secret också.")
    s = st.load()
    s["oauth_client_id"], s["oauth_client_secret"] = client_id, client_secret
    st.save(s)
    return web.json_response({"ok": True})


async def google_login(request: web.Request) -> web.Response:
    client_id, _ = _oauth_client()
    if not client_id:
        return _error("Google-inloggning är inte konfigurerad. Fyll i OAuth-klienten under appens Konfiguration.")
    url, pending = g.new_login(client_id)
    logins: dict = request.app["rt"]["pending_logins"]
    now = time.time()
    for state in [s for s, p in logins.items() if now - p.created > LOGIN_TTL]:
        del logins[state]
    logins[pending.state] = pending
    return web.json_response({"url": url})


async def google_finish(request: web.Request) -> web.Response:
    body = await request.json()
    logins: dict = request.app["rt"]["pending_logins"]
    code, state = g.parse_redirect(body.get("redirect", ""))
    if state:
        pending = logins.get(state)
    else:
        pending = max(logins.values(), key=lambda p: p.created, default=None)
    if not pending or time.time() - pending.created > LOGIN_TTL:
        return _error("Inloggningen har gått ut eller hör till en omstartad app. Tryck på Logga in med Google igen.")
    client_id, client_secret = _oauth_client()
    try:
        tokens = await g.exchange_code(request.app["http"], client_id, client_secret, code, pending.verifier)
    except g.GoogleError as err:
        raise g.GoogleError(
            f"{err}. Koden kan bara användas en gång och går ut efter några minuter: logga in igen och klistra in den nya adressen direkt."
        ) from err
    logins.clear()
    request.app["rt"]["google_token"] = tokens["access_token"]
    cloud = g.GoogleCloud(request.app["http"], tokens["access_token"])
    email = await cloud.email()
    s = st.load()
    s["google_email"] = email
    st.save(s)
    try:
        projects, warning = await cloud.list_projects(), ""
    except g.GoogleError as err:
        # Usually Cloud Resource Manager API is off in the OAuth client's project; the user can type the ID.
        LOG.warning("Could not list projects: %s", err)
        projects, warning = [], str(err)
    return web.json_response({"email": email, "projects": projects, "warning": warning})


async def google_projects(request: web.Request) -> web.Response:
    token = request.app["rt"].get("google_token")
    if not token:
        return _error("Logga in med Google först.")
    cloud = g.GoogleCloud(request.app["http"], token)
    return web.json_response({"projects": await cloud.list_projects()})


async def google_setup(request: web.Request) -> web.Response:
    token = request.app["rt"].get("google_token")
    if not token:
        return _error("Logga in med Google först.")
    project_id = ((await request.json()).get("project_id") or "").strip()
    if not project_id:
        return _error("Välj ett projekt.")
    key = await g.GoogleCloud(request.app["http"], token).setup_project(project_id)
    _store_key(key)
    s = st.load()
    s["project_id"] = project_id
    st.save(s)
    return web.json_response({"ok": True, "client_email": key.get("client_email")})


async def upload_key(request: web.Request) -> web.Response:
    """Fallback without Google sign-in: the user uploads a service account key themselves."""
    body = await request.json()
    key = body.get("key")
    if not isinstance(key, dict):
        return _error("Filen är ingen giltig JSON-nyckel.")
    _store_key(key)
    s = st.load()
    s["project_id"] = (body.get("project_id") or key.get("project_id") or s["project_id"]).strip()
    st.save(s)
    return web.json_response({"ok": True, "project_id": s["project_id"]})


async def entities(request: web.Request) -> web.Response:
    return web.json_response({"entities": await request.app["ha"].entities()})


async def save_settings(request: web.Request) -> web.Response:
    body = await request.json()
    s = st.load()
    if "domains" in body:
        s["domains"] = [d for d in body["domains"] if d in cw.SUPPORTED_DOMAINS]
    if "entities" in body:
        cleaned = {}
        for entity_id, data in (body["entities"] or {}).items():
            setting = cw.EntitySetting.from_dict(data or {})
            if not setting.is_empty():
                cleaned[entity_id] = {
                    "expose": setting.expose,
                    "name": setting.name,
                    "aliases": setting.aliases,
                    "room": setting.room,
                }
        s["entities"] = cleaned
    if "report_state" in body:
        s["report_state"] = bool(body["report_state"])
    if "secure_devices_pin" in body:
        s["secure_devices_pin"] = str(body["secure_devices_pin"] or "").strip()
    if "sync_interval" in body:
        try:
            minutes = int(body["sync_interval"] or 0)
        except (TypeError, ValueError):
            minutes = -1
        if minutes not in SYNC_INTERVALS:
            return _error("Ogiltigt synkintervall.")
        if minutes != s["sync_interval"]:
            # Count the new interval from now, not from the last automatic sync.
            request.app["rt"]["last_auto_sync"] = time.time()
        s["sync_interval"] = minutes
    st.save(s)
    return web.json_response({"ok": True})


async def apply(request: web.Request) -> web.Response:
    """Write the YAML, load it into Home Assistant and ask Google to sync."""
    ha: HomeAssistant = request.app["ha"]
    s = st.load()
    if not s["project_id"]:
        return _error("Inget Google-projekt valt än.")
    if not _config_dir_ok():
        return _error(f"Hittar inte Home Assistants configuration.yaml i {CONFIG_DIR}. Installera om appen och försök igen.")
    if not _has_key():
        return _error("Nyckeln till Google-projektet saknas. Gör klart inloggningssteget först.")
    # Only to leave out Google-only aliases that Home Assistant already sends itself.
    try:
        ha_aliases = {e["entity_id"]: e["ha_aliases"] for e in await ha.entities() if e.get("ha_aliases")}
    except (HAError, aiohttp.ClientError):
        ha_aliases = {}
    config = cw.build_config(
        s["project_id"], s["domains"], s["entities"], s["report_state"], s["secure_devices_pin"], ha_aliases
    )
    previous = cw.write_config(CONFIG_DIR, config)
    include_added = False
    try:
        include_added = cw.ensure_include(CONFIG_DIR)
        check = await ha.check_config()
    except Exception:
        cw.restore_config(CONFIG_DIR, previous)
        if include_added:
            cw.remove_include(CONFIG_DIR)
        raise
    if (check or {}).get("result") != "valid":
        # Put the files back as they were, so a restart never loads a configuration Home Assistant rejected.
        cw.restore_config(CONFIG_DIR, previous)
        if include_added:
            cw.remove_include(CONFIG_DIR)
        return _error(
            f"Home Assistant godkände inte konfigurationen, så inget ändrades: {(check or {}).get('errors')}"
        )

    if include_added or not await ha.ga_loaded():
        return web.json_response({"ok": True, "restart_required": True})

    # reload re-reads the YAML and syncs every linked user itself.
    await ha.call_service("google_assistant", "reload")
    return web.json_response({"ok": True, "restart_required": False, "synced": bool(_linked_agent_users())})


async def sync_now(request: web.Request) -> web.Response:
    """The "Sync now" button: Google fetches the device list from Home Assistant again."""
    ha: HomeAssistant = request.app["ha"]
    if not await ha.ga_loaded():
        return _error("Google-kopplingen är inte inläst i Home Assistant än. Tryck Spara och synka och starta om.")
    if not await _request_sync(ha):
        return _error("Inget Google-konto är länkat än. Länka i Google Home-appen först (steg 4).")
    return web.json_response({"ok": True})


async def google_devices(request: web.Request) -> web.Response:
    """What Google Home has right now, straight from HomeGraph, with the app's own key."""
    users = _linked_agent_users()
    if not users:
        return web.json_response({"linked": False, "devices": []})
    key = _load_key()
    if not key:
        return _error("Nyckeln till Google-projektet saknas.")
    token = await g.service_account_token(request.app["http"], key)
    devices: dict[str, dict] = {}
    for user in users:
        for device in await g.homegraph_devices(request.app["http"], token, user) or []:
            devices.setdefault(device["id"], device)
    return web.json_response({"linked": True, "devices": list(devices.values())})


async def check_link(request: web.Request) -> web.Response:
    """Ask Google directly which Home Assistant users are linked, and repair Home Assistant's record.

    Each Home Assistant user who could have signed in from the Google Home app is looked up in
    HomeGraph with the app's key. Google answers 404 for users it does not know in this project.
    For linked users that Home Assistant has lost track of, a sync is requested, which makes Google
    send a SYNC to Home Assistant, so Home Assistant records the user again.
    """
    ha: HomeAssistant = request.app["ha"]
    s = st.load()
    key = _load_key()
    if not s["project_id"] or not key:
        return _error("Gör klart steg 2 först: appen behöver Google-projektets nyckel för att fråga Google.")
    stored = _stored_agent_users()
    candidates = list(stored)
    users_by_id: dict[str, str] = {}
    try:
        for user in await ha.users():
            users_by_id[user["id"]] = user.get("name") or user["id"]
            if user["id"] not in candidates:
                candidates.append(user["id"])
    except (HAError, aiohttp.ClientError, KeyError, TypeError, ValueError) as err:
        LOG.warning("Could not list Home Assistant users: %s", err)
    token = await g.service_account_token(request.app["http"], key)
    probes: dict[str, dict] = {}
    for user_id in candidates:
        probes[user_id] = await g.homegraph_probe(request.app["http"], token, user_id)
    linked = [u for u, p in probes.items() if p["linked"]]
    LOG.info("Link check in %s: %s", s["project_id"], {u: (p["sync_status"], p["request_sync_status"]) for u, p in probes.items()})

    s["linked_agent_users"] = sorted(linked)
    st.save(s)
    repaired = [u for u in linked if u not in stored]
    ga_loaded = await ha.ga_loaded()
    # A successful requestSync already makes Google send a SYNC, which is what records the user
    # in Home Assistant again; ask through Home Assistant too, as that is what it does itself.
    if repaired and ga_loaded:
        for user_id in repaired:
            try:
                await ha.call_service("google_assistant", "request_sync", {"agent_user_id": user_id})
            except HAError as err:
                LOG.warning("request_sync for %s failed: %s", user_id, err)
    return web.json_response(
        {
            "project_id": s["project_id"],
            "service_account": key.get("client_email", ""),
            "ga_loaded": ga_loaded,
            "linked": [
                {"user": users_by_id.get(u, u), "devices": probes[u]["devices"], "repaired": u in repaired}
                for u in linked
            ],
            "stale": [users_by_id.get(u, u) for u in stored if u not in linked],
            "stored": len(stored),
            "checked_users": len(candidates),
            "details": [
                {"user": users_by_id.get(u, u), "id": u, "stored": u in stored, **p} for u, p in probes.items()
            ],
        }
    )


async def nest_enable(request: web.Request) -> web.Response:
    """Turn on the APIs Home Assistant's Nest integration needs, in the app's Google project."""
    token = request.app["rt"].get("google_token")
    if not token:
        return _error("Logga in med Google i steg 2 först (inloggningen gäller tills appen startas om).")
    s = st.load()
    project_id = ((await request.json()).get("project_id") or s["project_id"]).strip()
    if not project_id:
        return _error("Inget Google-projekt valt än.")
    await g.GoogleCloud(request.app["http"], token).enable_apis(project_id, g.NEST_APIS)
    return web.json_response({"ok": True, "project_id": project_id})


async def restart(request: web.Request) -> web.Response:
    await request.app["ha"].call_service("homeassistant", "restart")
    return web.json_response({"ok": True})


async def auto_sync_once(app: web.Application, now: float | None = None) -> bool:
    """Ask Google to sync if the chosen interval has passed. Returns True if it asked.

    The result is kept in memory and shown in the app. Home Assistant syncs by itself on every
    restart and reload, so the first automatic sync comes one interval after the app started.
    """
    now = time.time() if now is None else now
    minutes = st.load().get("sync_interval") or 0
    rt = app["rt"]
    if not minutes or now - rt.setdefault("last_auto_sync", now) < minutes * 60:
        return False
    rt["last_auto_sync"] = now
    ha: HomeAssistant = app["ha"]
    try:
        if not await ha.ga_loaded():
            ok, message = False, "Google-kopplingen är inte inläst i Home Assistant."
        elif not await _request_sync(ha):
            ok, message = False, "Inget Google-konto är länkat än."
        else:
            ok, message = True, ""
    except (HAError, aiohttp.ClientError) as err:
        ok, message = False, str(err)
    if not ok:
        LOG.warning("Automatic sync skipped: %s", message)
    rt["auto_sync"] = {"time": now, "ok": ok, "message": message}
    return True


async def _auto_sync_loop(app: web.Application) -> None:
    while True:
        await asyncio.sleep(AUTO_SYNC_TICK)
        try:
            await auto_sync_once(app)
        except Exception:  # never let one bad round stop the loop
            LOG.exception("Automatic sync failed")


async def _startup(app: web.Application) -> None:
    app["http"] = aiohttp.ClientSession()
    app["ha"] = HomeAssistant(app["http"])
    app["rt"]["last_auto_sync"] = time.time()
    app["auto_sync_task"] = asyncio.create_task(_auto_sync_loop(app))


async def _cleanup(app: web.Application) -> None:
    app["auto_sync_task"].cancel()
    await app["http"].close()


ROUTES = {
    ("GET", "/"): index,
    ("GET", "/api/status"): status,
    ("POST", "/api/google/client"): google_client,
    ("POST", "/api/google/login"): google_login,
    ("POST", "/api/google/finish"): google_finish,
    ("GET", "/api/google/projects"): google_projects,
    ("POST", "/api/google/setup"): google_setup,
    ("POST", "/api/key"): upload_key,
    ("GET", "/api/entities"): entities,
    ("POST", "/api/settings"): save_settings,
    ("POST", "/api/apply"): apply,
    ("POST", "/api/restart"): restart,
    ("POST", "/api/sync"): sync_now,
    ("GET", "/api/google/devices"): google_devices,
    ("POST", "/api/nest/enable"): nest_enable,
    ("POST", "/api/google/check-link"): check_link,
}


def normalize_path(path: str) -> str:
    """Ingress can send paths like "////" or "//api/status"; collapse the extra slashes."""
    path = re.sub(r"/{2,}", "/", path or "/")
    if len(path) > 1:
        path = path.rstrip("/")
    return path or "/"


async def dispatch(request: web.Request) -> web.StreamResponse:
    handler = ROUTES.get((request.method, normalize_path(request.path)))
    if handler is None:
        return web.Response(status=404, text="Not found")
    return await handler(request)


def make_app() -> web.Application:
    app = web.Application(middlewares=[ingress_only])
    app["rt"] = {"pending_logins": {}, "google_token": None}
    app.on_startup.append(_startup)
    app.on_cleanup.append(_cleanup)
    app.router.add_route("*", "/{tail:.*}", dispatch)
    return app


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    web.run_app(make_app(), port=int(os.environ.get("PORT", "8099")))
