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

_TOP_LEVEL_GA = re.compile(r"^google_assistant\s*:", re.MULTILINE)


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

    # Aliases set in Home Assistant (the ones Assist and Voice PE use) are added to Google's aliases.
    ha_aliases = ha_aliases or {}
    entity_config: dict = {}
    for entity_id in sorted(set(entities) | set(ha_aliases)):
        setting = EntitySetting.from_dict(entities.get(entity_id) or {})
        for alias in ha_aliases.get(entity_id, []):
            if alias.strip() and alias.strip() not in setting.aliases:
                setting.aliases.append(alias.strip())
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


def write_config(config_dir: str, config: dict) -> str:
    path = os.path.join(config_dir, SUBDIR)
    os.makedirs(path, exist_ok=True)
    target = os.path.join(path, YAML_NAME)
    tmp = target + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(render_yaml(config))
    os.replace(tmp, target)
    return target


def ensure_include(config_dir: str) -> bool:
    """Make sure configuration.yaml includes our file. Returns True if it was changed."""
    main = os.path.join(config_dir, "configuration.yaml")
    text = ""
    if os.path.exists(main):
        with open(main, encoding="utf-8") as fh:
            text = fh.read()
    if INCLUDE_LINE in text:
        return False
    if _TOP_LEVEL_GA.search(text):
        raise ConfigConflict(
            "configuration.yaml already has a google_assistant: section. "
            "Remove or comment it out, then try again."
        )
    if os.path.exists(main):
        shutil.copy2(main, main + ".google_home_sync.bak")
    addition = f"\n{MARKER}\n{INCLUDE_LINE}\n"
    with open(main, "a", encoding="utf-8") as fh:
        if text and not text.endswith("\n"):
            fh.write("\n")
        fh.write(addition)
    return True
