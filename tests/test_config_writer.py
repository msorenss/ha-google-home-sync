import os

import pytest
import yaml

from app import config_writer as cw


class IncludeLoader(yaml.SafeLoader):
    pass


IncludeLoader.add_constructor("!include", lambda loader, node: {"include": loader.construct_scalar(node)})


def test_build_config_domains_and_overrides():
    cfg = cw.build_config(
        "my-proj",
        ["light", "switch", "bogus"],
        {
            "light.kitchen": {"expose": False},
            "sensor.temp": {"expose": True, "name": "Temperaturen", "aliases": "temp, värme", "room": "Kök"},
            "switch.empty": {"expose": None, "name": ""},
            "zone.home": {"expose": True},
        },
        secure_devices_pin="1234",
    )
    assert cfg["project_id"] == "my-proj"
    assert cfg["expose_by_default"] is True
    assert cfg["exposed_domains"] == ["light", "switch"]
    assert cfg["secure_devices_pin"] == "1234"
    assert cfg["entity_config"] == {
        "light.kitchen": {"expose": False},
        "sensor.temp": {"expose": True, "name": "Temperaturen", "aliases": ["temp", "värme"], "room": "Kök"},
    }


def test_no_domains_exposes_nothing_by_default():
    cfg = cw.build_config("p", [], {})
    assert cfg["exposed_domains"] == []
    assert "entity_config" not in cfg


def test_project_id_required():
    with pytest.raises(ValueError):
        cw.build_config("", ["light"], {})


def test_render_yaml_round_trips_with_include():
    cfg = cw.build_config("p", ["light"], {"light.a": {"name": "Å"}})
    data = yaml.load(cw.render_yaml(cfg), Loader=IncludeLoader)
    assert data["service_account"] == {"include": "service_account.json"}
    assert data["entity_config"]["light.a"]["name"] == "Å"


def test_ensure_include_appends_once_and_backs_up(tmp_path):
    main = tmp_path / "configuration.yaml"
    main.write_text("default_config:\nhttp:\n  ssl_certificate: /ssl/fullchain.pem")
    assert cw.ensure_include(str(tmp_path)) is True
    assert cw.ensure_include(str(tmp_path)) is False
    text = main.read_text()
    assert text.count(cw.INCLUDE_LINE) == 1
    assert "ssl_certificate: /ssl/fullchain.pem\n" in text
    assert (tmp_path / "configuration.yaml.google_home_sync.bak").exists()


def test_ensure_include_refuses_existing_block(tmp_path):
    (tmp_path / "configuration.yaml").write_text("google_assistant:\n  project_id: x\n")
    with pytest.raises(cw.ConfigConflict):
        cw.ensure_include(str(tmp_path))


def test_write_service_account_validates_and_restricts(tmp_path):
    with pytest.raises(ValueError):
        cw.write_service_account(str(tmp_path), {"client_email": "a"})
    path = cw.write_service_account(str(tmp_path), {"client_email": "a", "private_key": "k"})
    assert oct(os.stat(path).st_mode & 0o777) == "0o600"
    assert cw.has_service_account(str(tmp_path))


def test_ha_aliases_are_merged_without_duplicates():
    cfg = cw.build_config("p", ["light"], {"light.a": {"aliases": ["Lampan"]}}, ha_aliases={"light.a": ["Lampan", "Taket"], "light.b": ["Bordet"]})
    assert cfg["entity_config"]["light.a"]["aliases"] == ["Lampan", "Taket"]
    assert cfg["entity_config"]["light.b"] == {"aliases": ["Bordet"]}
