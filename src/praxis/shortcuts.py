"""Shared Desktop shortcuts. The phone only knows app names and opaque IDs."""

from __future__ import annotations

import hashlib
import json
from typing import TYPE_CHECKING

from fastapi import HTTPException
from pydantic import BaseModel, Field

from .application_icons import application_icon
from .models import ActionPreset, AppConfig, Device, Permission, ShortcutPin

if TYPE_CHECKING:
    from .app import Runtime

DEFAULT_ORDER = (
    "action_rotate_next",
    "action_screenshot",
    "action_window_left",
    "action_window_right",
    "action_window_max",
    "action_window_min",
)


class ShortcutUpdate(BaseModel, extra="forbid", strict=True):
    revision: str = Field(min_length=24, max_length=24)
    items: list[ShortcutPin] = Field(min_length=1, max_length=6)


def allowed(device: Device) -> bool:
    return (
        device.enabled
        and Permission.ACTION_EXECUTE in device.permissions
        and "profile_desktop" in device.allowed_profile_ids
    )


def app_key(identifier: str) -> str:
    # Windows shortcuts and macOS bundle identifiers contain absolute paths.
    return "app:" + hashlib.sha256(identifier.encode()).hexdigest()


def installed(applications: list[dict[str, str]]) -> dict[str, dict[str, str]]:
    result = {}
    for item in applications:
        name = item["name"].strip()
        identifier = item["id"]
        if (
            1 <= len(name) <= 80
            and name.isprintable()
            and 1 <= len(identifier) <= 2048
            and identifier.isprintable()
        ):
            result[app_key(identifier)] = {"id": identifier, "name": name}
    return result


def controls(runtime: Runtime, config: AppConfig) -> list[dict[str, str]]:
    profile = config.find_profile("profile_desktop")
    if not profile or not any(w.id == "workspace_quick" for w in profile.workspaces):
        raise HTTPException(409, "Desktop shortcuts are unavailable.")
    ranks = {key: pos for pos, key in enumerate(DEFAULT_ORDER)}
    choices = []
    for workspace in profile.workspaces:
        for component in workspace.components:
            if component.type != "button" or component.id.startswith("app:"):
                continue
            preset = config.find_preset(component.config["action_preset_id"])
            if (
                not preset
                or not preset.enabled
                or not runtime.actions.preset_support(preset).get("supported")
            ):
                continue
            name = component.label or preset.name
            if (preset.id, name) in {
                ("action_window_left", "Left"),
                ("action_window_right", "Right"),
            }:
                name = "Snap " + name.lower()
            choices.append({"id": component.id, "name": name, "preset": preset.id})
    return sorted(choices, key=lambda item: ranks.get(item["preset"], len(ranks)))


def revision(config: AppConfig, choices: list[dict[str, str]]) -> str:
    data = [[pin.model_dump() for pin in config.desktop_shortcuts], choices]
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()[:24]


def check_access(runtime: Runtime, config: AppConfig, device_id: str | None) -> None:
    if device_id is not None:
        device = config.find_device(device_id)
        if not device or not allowed(device):
            raise HTTPException(403, "Desktop action permission required.")
        if runtime.active_device_id != device_id:
            raise HTTPException(409, "Connect this phone to the PC first.")


def editor(runtime: Runtime, device_id: str | None, update: ShortcutUpdate | None) -> dict:
    apps = installed(runtime.applications)

    def save(config: AppConfig) -> None:
        check_access(runtime, config, device_id)
        choices = controls(runtime, config)
        if update.revision != revision(config, choices):
            raise HTTPException(409, "Shortcuts changed on another device. Reload to continue.")
        valid = {item["id"] for item in choices} | apps.keys()
        ids = {pin.id for pin in update.items}
        if len(ids) != len(update.items):
            raise HTTPException(400, "Choose each shortcut only once.")
        if not ids <= valid:
            raise HTTPException(409, "A shortcut is unavailable. Reload to choose another.")
        config.desktop_shortcuts = update.items

    config = runtime.store.mutate(save) if update else runtime.store.config
    check_access(runtime, config, device_id)
    choices = controls(runtime, config)
    return {
        "revision": revision(config, choices),
        "items": [item.model_dump() for item in config.desktop_shortcuts],
        "controls": choices,
        "apps": [{"id": key, "name": item["name"]} for key, item in apps.items()],
    }


def mobile_items(runtime: Runtime, config: AppConfig) -> list[dict]:
    if not config.desktop_shortcuts:
        return []
    apps = installed(runtime.applications)
    items = []
    for pin in config.desktop_shortcuts:
        item = pin.model_dump()
        if pin.id.startswith("app:"):
            target = apps.get(pin.id)
            item["missing"] = target is None
            if target:
                item["icon_png"] = application_icon(target["id"])
            if target and not pin.label:
                item["label"] = target["name"]
        items.append(item)
    return items


def app_preset(
    runtime: Runtime, config: AppConfig, device: Device, key: str
) -> ActionPreset | None:
    if not allowed(device) or not any(pin.id == key for pin in config.desktop_shortcuts):
        return None
    target = installed(runtime.applications).get(key)
    if not target:
        return None
    # The action runner resolves this identifier against the OS again on every launch.
    return ActionPreset(
        id=key,
        name=target["name"],
        action_type="app.launch",
        config={"application_id": target["id"]},
    )
