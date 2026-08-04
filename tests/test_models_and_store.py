from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

import praxis.config_store as config_store_module
from praxis.config_store import ConfigStore
from praxis.models import AppConfig, Component, Device, ServerSettings
from praxis.seed import build_default_config


def test_default_config_contains_requested_action_catalog_components() -> None:
    config = build_default_config()
    component_types = {
        component.type
        for profile in config.profiles
        for workspace in profile.workspaces
        for component in workspace.components
    }
    assert {"button", "touchpad", "keyboard", "slider", "dial", "transfer", "joystick", "sensor", "feedback"} <= component_types
    assert len(config.profiles) >= 2
    assert config.server.local_hostname.startswith("praxis-")
    screenshot = next(
        preset for preset in config.action_presets if preset.action_type == "screenshot.take"
    )
    assert screenshot.config["save_directory"] == "share"


def test_schema_one_config_gains_keyboard_workspace_and_permission(tmp_path: Path) -> None:
    config = build_default_config()
    config.schema_version = 1
    desktop = config.find_profile("profile_desktop")
    assert desktop is not None
    desktop.workspaces = [item for item in desktop.workspaces if item.id != "workspace_keyboard"]
    config.devices.append(
        Device(
            id="device_legacy",
            secret_hash="deadbeef",
            permissions=["action.execute", "input.pointer"],
            allowed_profile_ids=[profile.id for profile in config.profiles],
            active_profile_id="profile_desktop",
        )
    )
    tmp_path.mkdir(parents=True, exist_ok=True)
    (tmp_path / "config.json").write_text(
        json.dumps(config.model_dump(mode="json"), ensure_ascii=False),
        encoding="utf-8",
    )

    migrated = ConfigStore(tmp_path).config

    assert migrated.schema_version == 2
    assert any(
        component.type == "keyboard"
        for workspace in migrated.find_profile("profile_desktop").workspaces
        for component in workspace.components
    )
    assert "input.keyboard" in migrated.find_device("device_legacy").permissions


def test_schema_one_config_does_not_expand_a_restricted_device(tmp_path: Path) -> None:
    config = build_default_config()
    config.schema_version = 1
    config.devices.append(
        Device(
            id="device_restricted",
            secret_hash="deadbeef",
            permissions=[],
            allowed_profile_ids=[profile.id for profile in config.profiles],
            active_profile_id="profile_desktop",
        )
    )
    tmp_path.mkdir(parents=True, exist_ok=True)
    (tmp_path / "config.json").write_text(
        json.dumps(config.model_dump(mode="json"), ensure_ascii=False),
        encoding="utf-8",
    )

    migrated = ConfigStore(tmp_path).config

    assert "input.keyboard" not in migrated.find_device("device_restricted").permissions


def test_trackpad_rotation_is_normalized_and_validated() -> None:
    default_config = Component(type="touchpad").config
    assert default_config["rotation_degrees"] == 0
    assert default_config["interpolation_ms"] == 8
    assert default_config["inertia_delay_ms"] == 24
    assert default_config["inertia_ms"] == 96
    assert Component(type="touchpad", config={"rotation_degrees": "90"}).config[
        "rotation_degrees"
    ] == 90
    assert Component(type="touchpad", config={"interpolation_ms": "12"}).config[
        "interpolation_ms"
    ] == 12
    with pytest.raises(ValidationError):
        Component(type="touchpad", config={"rotation_degrees": 45})
    for invalid_interpolation in (-1, 33, float("nan")):
        with pytest.raises(ValidationError):
            Component(type="touchpad", config={"interpolation_ms": invalid_interpolation})
    for invalid_delay in (3, 65, float("nan")):
        with pytest.raises(ValidationError):
            Component(type="touchpad", config={"inertia_delay_ms": invalid_delay})
    for invalid_inertia in (-1, 201, float("nan")):
        with pytest.raises(ValidationError):
            Component(type="touchpad", config={"inertia_ms": invalid_inertia})


def test_legacy_touchpad_display_names_are_migrated() -> None:
    payload = build_default_config().model_dump(mode="json")
    component = next(
        component
        for profile in payload["profiles"]
        for workspace in profile["workspaces"]
        for component in workspace["components"]
        if component["type"] == "touchpad"
    )
    workspace = next(
        workspace
        for profile in payload["profiles"]
        for workspace in profile["workspaces"]
        if component in workspace["components"]
    )
    workspace["name"] = "タッチパッド"
    component["label"] = "タッチパッド"

    migrated = AppConfig.model_validate(payload)
    migrated_component = next(
        item
        for profile in migrated.profiles
        for migrated_workspace in profile.workspaces
        for item in migrated_workspace.components
        if item.type == "touchpad"
    )
    migrated_workspace = next(
        item
        for profile in migrated.profiles
        for item in profile.workspaces
        if migrated_component in item.components
    )
    assert migrated_workspace.name == "トラックパッド"
    assert migrated_component.label == "トラックパッド"


def test_store_persists_device_settings(tmp_path: Path) -> None:
    store = ConfigStore(tmp_path)
    profile_ids = [profile.id for profile in store.config.profiles]

    def add_device(config: AppConfig) -> None:
        config.devices.append(
            Device(
                id="device_saved",
                name="iPhone",
                secret_hash="deadbeef",
                allowed_profile_ids=profile_ids,
                active_profile_id=profile_ids[-1],
            )
        )

    store.mutate(add_device)
    loaded = ConfigStore(tmp_path).config
    device = loaded.find_device("device_saved")
    assert device is not None
    assert device.name == "iPhone"
    assert device.active_profile_id == profile_ids[-1]
    assert json.loads((tmp_path / "config.json").read_text(encoding="utf-8"))["devices"][0]["id"] == "device_saved"


def test_store_persists_the_preferred_connection_host(tmp_path: Path) -> None:
    store = ConfigStore(tmp_path)
    store.mutate(
        lambda config: setattr(
            config.server,
            "preferred_advertise_host",
            "192.168.3.180",
        )
    )

    assert ConfigStore(tmp_path).config.server.preferred_advertise_host == "192.168.3.180"


def test_store_migrates_legacy_product_directory_and_branding(
    tmp_path: Path, monkeypatch
) -> None:
    legacy_name = "Local" + "Deck"
    legacy_host_prefix = "local" + "deck-"
    monkeypatch.setattr(
        config_store_module,
        "user_data_dir",
        lambda app_name, _author: str(tmp_path / app_name),
    )
    legacy_directory = tmp_path / legacy_name
    legacy_directory.mkdir()
    payload = build_default_config().model_dump(mode="json")
    payload["server"]["display_name"] = legacy_name
    payload["server"]["local_hostname"] = legacy_host_prefix + "12345678"
    payload["server"]["transfer_directory"] = "transfers"
    (legacy_directory / "config.json").write_text(
        json.dumps(payload, ensure_ascii=False), encoding="utf-8"
    )

    store = ConfigStore()

    assert store.data_dir == tmp_path / "Praxis"
    assert not legacy_directory.exists()
    assert store.config.server.display_name == "Praxis"
    assert store.config.server.local_hostname == "praxis-12345678"
    assert store.config.server.transfer_directory == "share"
    saved = json.loads(store.config_path.read_text(encoding="utf-8"))
    assert saved["server"]["display_name"] == "Praxis"


def test_active_profile_must_be_allowed() -> None:
    config = build_default_config().model_dump(mode="json")
    config["devices"] = [
        {
            "id": "bad",
            "name": "bad",
            "secret_hash": "x",
            "allowed_profile_ids": [config["profiles"][0]["id"]],
            "active_profile_id": config["profiles"][1]["id"],
        }
    ]
    with pytest.raises(ValidationError):
        AppConfig.model_validate(config)


def test_duplicate_device_ids_are_rejected() -> None:
    config = build_default_config().model_dump(mode="json")
    profile_id = config["profiles"][0]["id"]
    device = {
        "id": "duplicate",
        "name": "phone",
        "secret_hash": "x",
        "allowed_profile_ids": [profile_id],
        "active_profile_id": profile_id,
    }
    config["devices"] = [device, dict(device)]
    with pytest.raises(ValidationError):
        AppConfig.model_validate(config)


@pytest.mark.parametrize(
    "hostname",
    ["-bad", "bad-", "bad_name", "日本語", "a" * 64],
)
def test_local_hostname_validation(hostname: str) -> None:
    with pytest.raises(ValidationError):
        ServerSettings(local_hostname=hostname)


def test_local_hostname_normalizes_suffix() -> None:
    assert ServerSettings(local_hostname="My-Deck.local").local_hostname == "my-deck"
