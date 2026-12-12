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


def test_ha_aliases_are_left_to_home_assistant():
    # Home Assistant sends registry aliases itself; only extra aliases go in the YAML, without repeats.
    cfg = cw.build_config(
        "p",
        ["light"],
        {"light.a": {"aliases": ["lampan", "Fönstret", "Fönstret"]}},
        ha_aliases={"light.a": ["Lampan", "Taket"], "light.b": ["Bordet"]},
    )
    assert cfg["entity_config"] == {"light.a": {"aliases": ["Fönstret"]}}
    only_ha = cw.build_config("p", ["light"], {"light.a": {"aliases": ["Taket"]}}, ha_aliases={"light.a": ["Taket"]})
    assert "entity_config" not in only_ha


def test_finds_google_assistant_in_packages_and_split_files(tmp_path):
    (tmp_path / "configuration.yaml").write_text(
        "homeassistant:\n  packages:\n    voice:\n      google_assistant:\n        project_id: x\n"
    )
    (tmp_path / "packages").mkdir()
    (tmp_path / "packages" / "google.yaml").write_text("google_assistant:\n  project_id: y\n")
    (tmp_path / "integrations").mkdir()
    (tmp_path / "integrations" / "ga.yaml").write_text("google_assistant:\n  project_id: z\n")
    # Not configuration: ignored.
    (tmp_path / ".storage").mkdir()
    (tmp_path / ".storage" / "x.yaml").write_text("google_assistant:\n")
    (tmp_path / "automations.yaml").write_text("- alias: a\n  description: google_assistant: stays\n")
    found = cw.find_other_google_assistant(str(tmp_path))
    assert found == ["configuration.yaml:4", "integrations/ga.yaml:1", "packages/google.yaml:1"]
    with pytest.raises(cw.ConfigConflict, match="packages/google.yaml:1"):
        cw.ensure_include(str(tmp_path))


def test_own_include_is_not_a_conflict(tmp_path):
    main = tmp_path / "configuration.yaml"
    main.write_text("default_config:\n")
    cw.ensure_include(str(tmp_path))
    cw.write_config(str(tmp_path), cw.build_config("p", ["light"], {}))
    assert cw.find_other_google_assistant(str(tmp_path)) == []


def test_remove_include_undoes_ensure_include(tmp_path):
    main = tmp_path / "configuration.yaml"
    main.write_text("default_config:\nhttp:\n")
    cw.ensure_include(str(tmp_path))
    cw.remove_include(str(tmp_path))
    assert main.read_text() == "default_config:\nhttp:\n"


def test_restore_config(tmp_path):
    (tmp_path / "configuration.yaml").write_text("")
    assert cw.write_config(str(tmp_path), cw.build_config("old", [], {})) is None
    previous = cw.write_config(str(tmp_path), cw.build_config("new", [], {}))
    assert "project_id: old" in previous
    cw.restore_config(str(tmp_path), previous)
    target = tmp_path / cw.SUBDIR / cw.YAML_NAME
    assert "project_id: old" in target.read_text()
    cw.restore_config(str(tmp_path), None)
    assert not target.exists()
