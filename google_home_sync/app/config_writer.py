"""Writes Home Assistant's google_assistant configuration from the app's settings.

Everything the app writes lives in <config>/google_home_sync/, and configuration.yaml
gets a single include line pointing at it. Nothing else in configuration.yaml is touched.
"""

from __future__ import annotations

import json
import os
import re
import shutil
from dataclasses import dataclass, field

import yaml

# Domains Home Assistant's google_assistant integration can expose.
SUPPORTED_DOMAINS = [
    "alarm_control_panel",
    "button",
    "camera",
    "climate",
    "cover",
    "event",
    "fan",
    "group",
    "humidifier",
    "input_boolean",
    "input_button",
    "input_select",
    "light",
    "lock",
    "media_player",
    "scene",
    "script",
    "select",
    "sensor",
    "switch",
    "vacuum",
    "valve",
    "water_heater",
]

SUBDIR = "google_home_sync"
YAML_NAME = "google_assistant.yaml"
KEY_NAME = "service_account.json"
INCLUDE_LINE = f"google_assistant: !include {SUBDIR}/{YAML_NAME}"
MARKER = "# Managed by the Google Home Sync app"

_ANY_GA = re.compile(r"^(\s*)google_assistant\s*:")
# Folders in the config dir that never hold Home Assistant's own YAML configuration.
_SKIP_DIRS = {SUBDIR, ".storage", ".cloud", ".git", "custom_components", "deps", "tts", "www", "blueprints", "esphome", "node_modules"}
_MAX_SCAN_BYTES = 1_000_000


class ConfigConflict(Exception):
    """configuration.yaml already has a google_assistant block the app did not write."""


@dataclass
class EntitySetting:
    expose: bool | None = None  # None = follow the domain setting
    name: str = ""
    aliases: list[str] = field(default_factory=list)
    room: str = ""

    @classmethod
    def from_dict(cls, data: dict) -> "EntitySetting":
        aliases = data.get("aliases") or []
        if isinstance(aliases, str):
            aliases = [a.strip() for a in aliases.split(",")]
        return cls(
            expose=data.get("expose"),
            name=(data.get("name") or "").strip(),
            aliases=[a for a in (s.strip() for s in aliases) if a],
            room=(data.get("room") or "").strip(),
        )

    def is_empty(self) -> bool:
        return self.expose is None and not self.name and not self.aliases and not self.room


def build_config(
    project_id: str,
    domains: list[str],
    entities: dict[str, dict],
    report_state: bool = True,
    secure_devices_pin: str = "",
    ha_aliases: dict[str, list[str]] | None = None,
) -> dict:
    """Return the google_assistant config (without service_account) as a dict."""
    if not project_id:
        raise ValueError("project_id is required")

    config: dict = {
        "project_id": project_id,
        "report_state": bool(report_state),
        "expose_by_default": True,
        # An empty list exposes nothing by default, which is what we want when no domain is ticked.
        "exposed_domains": sorted(d for d in set(domains) if d in SUPPORTED_DOMAINS),
    }
    if secure_devices_pin:
        config["secure_devices_pin"] = str(secure_devices_pin)

    # Home Assistant sends the aliases set on an entity in its own registry (the ones Assist uses) to
    # Google by itself, on every sync. Copying them here would freeze them and list each one twice, so
    # entity_config only carries the extra, Google-only aliases, minus any that Home Assistant already sends.
    ha_aliases = ha_aliases or {}
    entity_config: dict = {}
    for entity_id in sorted(entities):
        setting = EntitySetting.from_dict(entities.get(entity_id) or {})
        own = {a.casefold() for a in ha_aliases.get(entity_id, [])}
        setting.aliases = [a for a in dict.fromkeys(setting.aliases) if a.casefold() not in own]
        if setting.is_empty():
            continue
        domain = entity_id.split(".", 1)[0]
        if domain not in SUPPORTED_DOMAINS:
            continue
        item: dict = {}
        if setting.expose is not None:
            item["expose"] = bool(setting.expose)
        if setting.name:
            item["name"] = setting.name
        if setting.aliases:
            item["aliases"] = setting.aliases
        if setting.room:
            item["room"] = setting.room
        entity_config[entity_id] = item
    if entity_config:
        config["entity_config"] = entity_config
    return config


def render_yaml(config: dict) -> str:
    body = yaml.safe_dump(config, sort_keys=False, allow_unicode=True, default_flow_style=False)
    return f"{MARKER}. Edit in the app, not here.\nservice_account: !include {KEY_NAME}\n{body}"


def write_service_account(config_dir: str, key: dict) -> str:
    for required in ("client_email", "private_key"):
        if not key.get(required):
            raise ValueError(f"service account JSON is missing {required}")
    path = os.path.join(config_dir, SUBDIR)
    os.makedirs(path, exist_ok=True)
    target = os.path.join(path, KEY_NAME)
    tmp = target + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(key, fh, indent=2)
    os.chmod(tmp, 0o600)
    os.replace(tmp, target)
    return target


def has_service_account(config_dir: str) -> bool:
    return os.path.isfile(os.path.join(config_dir, SUBDIR, KEY_NAME))


def write_config(config_dir: str, config: dict) -> str | None:
    """Write our google_assistant YAML. Returns the file's previous text (None if it was new)."""
    path = os.path.join(config_dir, SUBDIR)
    os.makedirs(path, exist_ok=True)
    target = os.path.join(path, YAML_NAME)
    previous = None
    if os.path.exists(target):
        with open(target, encoding="utf-8") as fh:
            previous = fh.read()
    _write_text(target, render_yaml(config))
    return previous


def restore_config(config_dir: str, previous: str | None) -> None:
    """Put back what write_config replaced: the old text, or no file if there was none."""
    target = os.path.join(config_dir, SUBDIR, YAML_NAME)
    if previous is None:
        if os.path.exists(target):
            os.remove(target)
    else:
        _write_text(target, previous)


def _write_text(target: str, text: str) -> None:
    tmp = target + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(text)
    os.replace(tmp, target)


def find_other_google_assistant(config_dir: str) -> list[str]:
    """Places outside the app's own file that define google_assistant:, as "file:line".

    Looks at the top level of every YAML file (where !include_dir_* and package files put it),
    and at any depth in configuration.yaml's inline packages and in folders named like packages.
    """
    found = []
    for root, dirs, files in os.walk(config_dir):
        dirs[:] = sorted(d for d in dirs if d not in _SKIP_DIRS and not d.startswith("."))
        for name in sorted(files):
            if not name.endswith((".yaml", ".yml")):
                continue
            full = os.path.join(root, name)
            rel = os.path.relpath(full, config_dir)
            try:
                if os.path.getsize(full) > _MAX_SCAN_BYTES:
                    continue
                with open(full, encoding="utf-8", errors="replace") as fh:
                    text = fh.read()
            except OSError:
                continue
            nested_ok = "package" in rel.lower() or (rel == "configuration.yaml" and re.search(r"^\s+packages\s*:", text, re.MULTILINE))
            for number, line in enumerate(text.splitlines(), start=1):
                if line.strip() == INCLUDE_LINE:
                    continue
                match = _ANY_GA.match(line)
                if match and (not match.group(1) or nested_ok):
                    found.append(f"{rel}:{number}")
    return found


def ensure_include(config_dir: str) -> bool:
    """Make sure configuration.yaml includes our file. Returns True if it was changed."""
    main = os.path.join(config_dir, "configuration.yaml")
    text = ""
    if os.path.exists(main):
        with open(main, encoding="utf-8") as fh:
            text = fh.read()
    others = find_other_google_assistant(config_dir)
    if others:
        raise ConfigConflict(
            "google_assistant: finns redan på " + ", ".join(others) + ". "
            "Ta bort eller kommentera bort det (appen sköter den delen nu) och försök igen."
        )
    if INCLUDE_LINE in text:
        return False
    if os.path.exists(main):
        shutil.copy2(main, main + ".google_home_sync.bak")
    addition = f"\n{MARKER}\n{INCLUDE_LINE}\n"
    with open(main, "a", encoding="utf-8") as fh:
        if text and not text.endswith("\n"):
            fh.write("\n")
        fh.write(addition)
    return True


def remove_include(config_dir: str) -> None:
    """Undo ensure_include: drop the marker and include lines it appended."""
    main = os.path.join(config_dir, "configuration.yaml")
    if not os.path.exists(main):
        return
    with open(main, encoding="utf-8") as fh:
        text = fh.read()
    addition = f"\n{MARKER}\n{INCLUDE_LINE}\n"
    if text.endswith(addition):
        text = text[: -len(addition)]
    else:
        text = "".join(line for line in text.splitlines(keepends=True) if line.strip() not in (MARKER, INCLUDE_LINE))
    _write_text(main, text)
