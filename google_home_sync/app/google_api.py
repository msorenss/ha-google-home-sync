"""Google sign-in and the Google Cloud setup the app does on the user's behalf.

Sign-in uses OAuth 2.0 for installed apps with PKCE and a loopback redirect. Home Assistant
runs on another machine than the browser, so the redirect to http://127.0.0.1 fails in the
browser; the user copies that address back into the app, which reads the code from it.
"""

from __future__ import annotations

import base64
import hashlib
import html
import json
import logging
import secrets
import time
from dataclasses import dataclass
from urllib.parse import parse_qs, urlencode, urlparse

import aiohttp

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"
REDIRECT_URI = "http://127.0.0.1:8765/"
SCOPES = ["openid", "email", "https://www.googleapis.com/auth/cloud-platform"]

CRM = "https://cloudresourcemanager.googleapis.com/v1"
SERVICE_USAGE = "https://serviceusage.googleapis.com/v1"
IAM = "https://iam.googleapis.com/v1"

SERVICE_ACCOUNT_ID = "ha-google-home-sync"
REQUIRED_APIS = ["homegraph.googleapis.com", "iam.googleapis.com"]
# What Home Assistant's Nest and Google Assistant SDK integrations need in the same project
# (Google Home -> Home Assistant).
NEST_APIS = ["smartdevicemanagement.googleapis.com", "pubsub.googleapis.com", "embeddedassistant.googleapis.com"]

HOMEGRAPH = "https://homegraph.googleapis.com/v1"
HOMEGRAPH_SCOPE = "https://www.googleapis.com/auth/homegraph"
JWT_GRANT = "urn:ietf:params:oauth:grant-type:jwt-bearer"
DEVICE_TYPE_PREFIX = "action.devices.types."
# Earlier versions (0.1.x-0.2.x) granted this role on the whole project. HomeGraph does not need it,
# and it would let the key act as any service account in the project, so the setup now removes it.
TOKEN_CREATOR_ROLE = "roles/iam.serviceAccountTokenCreator"


LOG = logging.getLogger("google_home_sync")


class GoogleError(Exception):
    pass


@dataclass
class PendingLogin:
    state: str
    verifier: str
    created: float


def new_login(client_id: str) -> tuple[str, PendingLogin]:
    """Return the Google sign-in URL and the values needed to finish it."""
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = secrets.token_urlsafe(16)
    params = {
        "client_id": client_id,
        "redirect_uri": REDIRECT_URI,
        "response_type": "code",
        "scope": " ".join(SCOPES),
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "state": state,
        "access_type": "online",
        "prompt": "select_account consent",
    }
    return f"{AUTH_URL}?{urlencode(params)}", PendingLogin(state, verifier, time.time())


def parse_redirect(pasted: str) -> tuple[str, str]:
    """Pull the authorization code and state out of the address the user pasted.

    Returns (code, state); state is "" when the user pasted only the code.
    """
    pasted = html.unescape((pasted or "").strip()).strip('"\'<> ')
    if not pasted:
        raise GoogleError("Klistra in adressen från webbläsaren.")
    if "code=" not in pasted and "error=" not in pasted and "?" not in pasted:
        return pasted, ""
    query = parse_qs(pasted.split("?", 1)[1] if "?" in pasted else pasted)
    if "error" in query:
        raise GoogleError(f"Google svarade: {query['error'][0]}")
    code = query.get("code", [""])[0]
    if not code:
        raise GoogleError("Hittade ingen kod i adressen. Kopiera hela adressen från adressfältet.")
    return code, query.get("state", [""])[0]


async def exchange_code(
    session: aiohttp.ClientSession, client_id: str, client_secret: str, code: str, verifier: str
) -> dict:
    data = {
        "client_id": client_id,
        "client_secret": client_secret,
        "code": code,
        "code_verifier": verifier,
        "grant_type": "authorization_code",
        "redirect_uri": REDIRECT_URI,
    }
    async with session.post(TOKEN_URL, data=data) as resp:
        body = await resp.json(content_type=None)
        if resp.status != 200:
            detail = body.get("error_description") or ""
            raise GoogleError(f"Inloggningen misslyckades ({body.get('error')}{': ' + detail if detail else ''})")
        return body


class GoogleCloud:
    """The few Google Cloud calls the setup needs, made with the user's access token."""

    def __init__(self, session: aiohttp.ClientSession, access_token: str):
        self._session = session
        self._headers = {"Authorization": f"Bearer {access_token}"}

    async def _call(self, method: str, url: str, payload: dict | None = None, ok=(200,)) -> tuple[int, dict]:
        async with self._session.request(method, url, json=payload, headers=self._headers) as resp:
            text = await resp.text()
            body = json.loads(text) if text else {}
            if resp.status not in ok:
                message = body.get("error", {}).get("message") if isinstance(body.get("error"), dict) else text
                raise GoogleError(f"Google Cloud svarade {resp.status}: {message}")
            return resp.status, body

    async def email(self) -> str:
        _, body = await self._call("GET", USERINFO_URL)
        return body.get("email", "")

    async def list_projects(self) -> list[dict]:
        projects: list[dict] = []
        token = ""
        while True:
            url = f"{CRM}/projects?filter=lifecycleState:ACTIVE"
            if token:
                url += f"&pageToken={token}"
            _, body = await self._call("GET", url)
            for p in body.get("projects", []):
                projects.append({"id": p["projectId"], "name": p.get("name", p["projectId"])})
            token = body.get("nextPageToken", "")
            if not token:
                return sorted(projects, key=lambda p: p["id"])

    async def enable_apis(self, project_id: str, apis: list[str] | None = None) -> None:
        _, op = await self._call(
            "POST",
            f"{SERVICE_USAGE}/projects/{project_id}/services:batchEnable",
            {"serviceIds": apis or REQUIRED_APIS},
        )
        await self._wait(op, SERVICE_USAGE)

    async def _wait(self, op: dict, base: str, timeout: float = 90) -> None:
        import asyncio

        deadline = time.time() + timeout
        while not op.get("done"):
            if time.time() > deadline:
                raise GoogleError("Google tog för lång tid på sig att aktivera API:erna. Försök igen om en minut.")
            await asyncio.sleep(2)
            _, op = await self._call("GET", f"{base}/{op['name']}")
        if "error" in op:
            raise GoogleError(f"Google Cloud: {op['error'].get('message')}")

    async def ensure_service_account(self, project_id: str) -> str:
        email = f"{SERVICE_ACCOUNT_ID}@{project_id}.iam.gserviceaccount.com"
        await self._call(
            "POST",
            f"{IAM}/projects/{project_id}/serviceAccounts",
            {"accountId": SERVICE_ACCOUNT_ID, "serviceAccount": {"displayName": "Home Assistant Google Home Sync"}},
            ok=(200, 409),
        )
        return email

    async def revoke_token_creator(self, project_id: str, email: str) -> bool:
        """Remove the project-wide Token Creator role that earlier versions gave the service account.

        Returns True if the policy was changed.
        """
        _, policy = await self._call("POST", f"{CRM}/projects/{project_id}:getIamPolicy", {})
        member = f"serviceAccount:{email}"
        changed = False
        for binding in policy.get("bindings", []):
            if binding.get("role") == TOKEN_CREATOR_ROLE and member in binding.get("members", []):
                binding["members"].remove(member)
                changed = True
        if not changed:
            return False
        policy["bindings"] = [b for b in policy["bindings"] if b.get("members")]
        await self._call("POST", f"{CRM}/projects/{project_id}:setIamPolicy", {"policy": policy})
        return True

    async def delete_old_keys(self, project_id: str, email: str, keep: str) -> int:
        """Delete the service account's other user-managed keys, so old keys stop working.

        keep is the resource name of the key that was just created. Returns how many were deleted.
        """
        base = f"{IAM}/projects/{project_id}/serviceAccounts/{email}/keys"
        _, body = await self._call("GET", f"{base}?keyTypes=USER_MANAGED")
        deleted = 0
        for key in body.get("keys", []):
            name = key.get("name", "")
            if not name or name == keep:
                continue
            await self._call("DELETE", f"{IAM}/{name}", ok=(200, 404))
            deleted += 1
        return deleted

    async def create_key(self, project_id: str, email: str, attempts: int = 5) -> dict:
        import asyncio

        url = f"{IAM}/projects/{project_id}/serviceAccounts/{email}/keys"
        for attempt in range(attempts):
            # A service account that was just created can take a few seconds to become visible.
            status, body = await self._call("POST", url, {}, ok=(200, 404))
            if status == 200:
                key = json.loads(base64.b64decode(body["privateKeyData"]))
                # The key's resource name, so older keys can be deleted without touching this one.
                key["_key_name"] = body.get("name", "")
                return key
            await asyncio.sleep(2 * (attempt + 1))
        raise GoogleError("Tjänstekontot skapades men gick inte att hämta en nyckel för. Försök igen om en minut.")

    async def setup_project(self, project_id: str) -> dict:
        """Enable the APIs, create the service account and return a new JSON key for it.

        Older keys of the service account are deleted, and the Token Creator role that earlier
        versions granted is removed. Both clean-ups are best effort: the new key works either way.
        """
        await self.enable_apis(project_id)
        email = await self.ensure_service_account(project_id)
        key = await self.create_key(project_id, email)
        keep = key.pop("_key_name", "")
        if keep:
            try:
                deleted = await self.delete_old_keys(project_id, email, keep)
                if deleted:
                    LOG.info("Deleted %s old key(s) of %s", deleted, email)
            except GoogleError as err:
                LOG.warning("Could not delete old keys of %s: %s", email, err)
        try:
            if await self.revoke_token_creator(project_id, email):
                LOG.info("Removed the Token Creator role from %s", email)
        except GoogleError as err:
            LOG.warning("Could not check the IAM policy of %s: %s", project_id, err)
        return key


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def signed_jwt(key: dict, scope: str, now: float | None = None) -> str:
    """A service account JWT for Google's token endpoint (RS256)."""
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding

    now = int(now if now is not None else time.time())
    header = {"alg": "RS256", "typ": "JWT"}
    if key.get("private_key_id"):
        header["kid"] = key["private_key_id"]
    claims = {
        "iss": key["client_email"],
        "scope": scope,
        "aud": key.get("token_uri") or TOKEN_URL,
        "iat": now,
        "exp": now + 3600,
    }
    signing_input = f"{_b64url(json.dumps(header).encode())}.{_b64url(json.dumps(claims).encode())}"
    private_key = serialization.load_pem_private_key(key["private_key"].encode(), password=None)
    signature = private_key.sign(signing_input.encode(), padding.PKCS1v15(), hashes.SHA256())
    return f"{signing_input}.{_b64url(signature)}"


async def service_account_token(session: aiohttp.ClientSession, key: dict, scope: str = HOMEGRAPH_SCOPE) -> str:
    try:
        assertion = signed_jwt(key, scope)
    except (KeyError, ValueError, TypeError) as err:
        raise GoogleError(f"Nyckeln till Google-projektet går inte att använda: {err}") from err
    async with session.post(key.get("token_uri") or TOKEN_URL, data={"grant_type": JWT_GRANT, "assertion": assertion}) as resp:
        body = await resp.json(content_type=None)
        if resp.status != 200:
            raise GoogleError(f"Google godkände inte nyckeln ({body.get('error')}: {body.get('error_description', '')})")
        return body["access_token"]


async def homegraph_call(
    session: aiohttp.ClientSession, access_token: str, method: str, payload: dict
) -> tuple[int, dict, str]:
    """POST to HomeGraph. Returns (status, body, Google's error message or "")."""
    headers = {"Authorization": f"Bearer {access_token}"}
    async with session.post(f"{HOMEGRAPH}/devices:{method}", json=payload, headers=headers) as resp:
        text = await resp.text()
        try:
            body = json.loads(text) if text else {}
        except json.JSONDecodeError:
            body = {}
        error = body.get("error") if isinstance(body, dict) else None
        message = (error.get("message") if isinstance(error, dict) else "") or ("" if resp.status == 200 else text[:200])
        return resp.status, body if isinstance(body, dict) else {}, message


def _simplify_devices(body: dict) -> list[dict]:
    # The devices are under "payload" in Google's answer; accept them at the top level too.
    raw = (body.get("payload") or {}).get("devices") or body.get("devices") or []
    devices = []
    for device in raw:
        name = device.get("name") or {}
        devices.append(
            {
                "id": device.get("id", ""),
                "name": name.get("name") or (name.get("defaultNames") or [""])[0],
                "nicknames": name.get("nicknames") or [],
                "type": (device.get("type") or "").removeprefix(DEVICE_TYPE_PREFIX).lower(),
                "room": device.get("roomHint", ""),
            }
        )
    return sorted(devices, key=lambda d: (d["room"].lower(), d["name"].lower()))


async def homegraph_devices(
    session: aiohttp.ClientSession, access_token: str, agent_user_id: str
) -> list[dict] | None:
    """The devices Google Home has for one Home Assistant user, simplified for the page.

    Returns None when Google answers 404 (it does not know the user in this project).
    """
    status, body, message = await homegraph_call(
        session, access_token, "sync", {"requestId": secrets.token_hex(8), "agentUserId": agent_user_id}
    )
    if status == 404:
        return None
    if status != 200:
        raise GoogleError(f"HomeGraph svarade {status}: {message}")
    return _simplify_devices(body)


async def homegraph_probe(session: aiohttp.ClientSession, access_token: str, agent_user_id: str) -> dict:
    """Ask HomeGraph about one user in two ways, for the link check, and keep Google's answers.

    devices:sync reads what Google has stored; devices:requestSync is what Home Assistant itself
    calls, and makes Google fetch the device list from Home Assistant again when it succeeds.
    """
    sync_status, body, sync_message = await homegraph_call(
        session, access_token, "sync", {"requestId": secrets.token_hex(8), "agentUserId": agent_user_id}
    )
    rs_status, _, rs_message = await homegraph_call(
        session, access_token, "requestSync", {"agentUserId": agent_user_id, "async": True}
    )
    return {
        "sync_status": sync_status,
        "sync_message": sync_message,
        "devices": len(_simplify_devices(body)) if sync_status == 200 else None,
        "request_sync_status": rs_status,
        "request_sync_message": rs_message,
        "linked": sync_status == 200 or rs_status == 200,
    }
