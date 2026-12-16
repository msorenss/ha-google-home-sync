"""The app's own saved settings, kept in /data so they survive updates."""

from __future__ import annotations

import json
import os

DATA_DIR = os.environ.get("DATA_DIR", "/data")
STATE_FILE = "state.json"
OPTIONS_FILE = "options.json"

DEFAULTS = {
    "project_id": "",
    "domains": ["light", "switch", "scene", "script"],
    "entities": {},
    "report_state": True,
    "secure_devices_pin": "",
    "google_email": "",
    # Minutes between automatic syncs to Google (0 = off). See server.SYNC_INTERVALS.
    "sync_interval": 0,
    # The Desktop OAuth client entered in the setup guide (overrides the Configuration tab).
    "oauth_client_id": "",
    "oauth_client_secret": "",
}


def _path(name: str) -> str:
    return os.path.join(DATA_DIR, name)


def load() -> dict:
    state = dict(DEFAULTS)
    try:
        with open(_path(STATE_FILE), encoding="utf-8") as fh:
            state.update(json.load(fh))
    except FileNotFoundError:
        pass
    return state


def save(state: dict) -> None:
    os.makedirs(DATA_DIR, exist_ok=True)
    tmp = _path(STATE_FILE) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(state, fh, indent=2, ensure_ascii=False)
    os.replace(tmp, _path(STATE_FILE))


def options() -> dict:
    """The options set on the app's Configuration tab (written by the Supervisor)."""
    try:
        with open(_path(OPTIONS_FILE), encoding="utf-8") as fh:
            return json.load(fh)
    except FileNotFoundError:
        return {}
