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
TOKEN_CREATOR_ROLE = "roles/iam.serviceAccountTokenCreator"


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

    async def enable_apis(self, project_id: str) -> None:
        _, op = await self._call(
            "POST", f"{SERVICE_USAGE}/projects/{project_id}/services:batchEnable", {"serviceIds": REQUIRED_APIS}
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

    async def grant_token_creator(self, project_id: str, email: str) -> None:
        _, policy = await self._call("POST", f"{CRM}/projects/{project_id}:getIamPolicy", {})
        member = f"serviceAccount:{email}"
        bindings = policy.setdefault("bindings", [])
        for binding in bindings:
            if binding.get("role") == TOKEN_CREATOR_ROLE:
                if member in binding.setdefault("members", []):
                    return
                binding["members"].append(member)
                break
        else:
            bindings.append({"role": TOKEN_CREATOR_ROLE, "members": [member]})
        await self._call("POST", f"{CRM}/projects/{project_id}:setIamPolicy", {"policy": policy})

    async def create_key(self, project_id: str, email: str, attempts: int = 5) -> dict:
        import asyncio

        url = f"{IAM}/projects/{project_id}/serviceAccounts/{email}/keys"
        for attempt in range(attempts):
            # A service account that was just created can take a few seconds to become visible.
            status, body = await self._call("POST", url, {}, ok=(200, 404))
            if status == 200:
                return json.loads(base64.b64decode(body["privateKeyData"]))
            await asyncio.sleep(2 * (attempt + 1))
        raise GoogleError("Tjänstekontot skapades men gick inte att hämta en nyckel för. Försök igen om en minut.")

    async def setup_project(self, project_id: str) -> dict:
        """Enable the APIs, create the service account and return a new JSON key for it."""
        await self.enable_apis(project_id)
        email = await self.ensure_service_account(project_id)
        try:
            await self.grant_token_creator(project_id, email)
        except GoogleError:
            # Not required for HomeGraph calls in a personal project; the key still works.
            pass
        return await self.create_key(project_id, email)
