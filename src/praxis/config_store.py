from __future__ import annotations

import json
import os
import threading
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile

from platformdirs import user_data_dir

from .models import AppConfig, Component, Permission, Workspace, new_id
from .seed import build_default_config, upgrade_factory_labels

APP_NAME = "Praxis"
LEGACY_APP_NAME = "Local" + "Deck"
LEGACY_HOST_PREFIX = "local" + "deck-"


def default_data_directory() -> Path:
    current = Path(user_data_dir(APP_NAME, APP_NAME))
    legacy = Path(user_data_dir(LEGACY_APP_NAME, LEGACY_APP_NAME))
    if current.exists() or not legacy.exists():
        return current
    try:
        legacy.rename(current)
    except OSError:
        return legacy
    return current


class ConfigStore:
    def __init__(self, data_dir: Path | None = None) -> None:
        self.data_dir = Path(data_dir or default_data_directory())
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.config_path = self.data_dir / "config.json"
        self._lock = threading.RLock()
        self._config = self._load_or_create()

    @property
    def config(self) -> AppConfig:
        with self._lock:
            return self._config.model_copy(deep=True)

    def replace(self, config: AppConfig) -> AppConfig:
        with self._lock:
            self._config = config.model_copy(deep=True)
            self._save_locked()
            return self._config.model_copy(deep=True)

    def mutate(self, callback: Callable[[AppConfig], None]) -> AppConfig:
        with self._lock:
            candidate = self._config.model_copy(deep=True)
            callback(candidate)
            candidate = AppConfig.model_validate(candidate.model_dump(mode="json"))
            self._config = candidate
            self._save_locked()
            return candidate.model_copy(deep=True)

    def backup(self, label: str = "manual") -> Path:
        safe_label = "".join(char for char in label if char.isascii() and char.isalnum())[:24]
        if not safe_label:
            safe_label = "manual"
        with self._lock:
            backup_directory = self.data_dir / "backups"
            backup_directory.mkdir(parents=True, exist_ok=True)
            try:
                backup_directory.chmod(0o700)
            except OSError:
                pass
            stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
            target = backup_directory / f"config-{safe_label}-{stamp}.json"
            payload = json.dumps(
                self._config.model_dump(mode="json"),
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
            )
            with NamedTemporaryFile(
                "w",
                encoding="utf-8",
                dir=backup_directory,
                delete=False,
                prefix="config-backup-",
                suffix=".tmp",
            ) as temporary:
                temporary.write(payload)
                temporary.flush()
                os.fsync(temporary.fileno())
                temp_name = temporary.name
            try:
                os.chmod(temp_name, 0o600)
                os.replace(temp_name, target)
            finally:
                try:
                    os.unlink(temp_name)
                except FileNotFoundError:
                    pass
            return target

    def _load_or_create(self) -> AppConfig:
        if not self.config_path.exists():
            config = build_default_config()
            self._config = config
            self._save_locked()
            return config
        try:
            data = json.loads(self.config_path.read_text(encoding="utf-8"))
            config = AppConfig.model_validate(data)
            migrated = False
            if config.server.display_name == LEGACY_APP_NAME:
                config.server.display_name = APP_NAME
                migrated = True
            if config.server.local_hostname.startswith(LEGACY_HOST_PREFIX):
                config.server.local_hostname = "praxis-" + config.server.local_hostname.removeprefix(
                    LEGACY_HOST_PREFIX
                )
                migrated = True
            if config.server.transfer_directory == "transfers":
                config.server.transfer_directory = "share"
                migrated = True
            if config.schema_version < 2:
                desktop_profile = config.find_profile("profile_desktop")
                has_keyboard = any(
                    component.type == "keyboard"
                    for profile in config.profiles
                    for workspace in profile.workspaces
                    for component in workspace.components
                )
                if desktop_profile and not has_keyboard:
                    workspace_ids = {
                        workspace.id
                        for profile in config.profiles
                        for workspace in profile.workspaces
                    }
                    component_ids = {
                        component.id
                        for profile in config.profiles
                        for workspace in profile.workspaces
                        for component in workspace.components
                    }
                    desktop_profile.workspaces.append(
                        Workspace(
                            id=(
                                "workspace_keyboard"
                                if "workspace_keyboard" not in workspace_ids
                                else new_id("workspace")
                            ),
                            name="キーボード",
                            icon="keyboard",
                            components=[
                                Component(
                                    id=(
                                        "component_keyboard"
                                        if "component_keyboard" not in component_ids
                                        else new_id("component")
                                    ),
                                    type="keyboard",
                                    label="キーボード",
                                    size="full",
                                )
                            ],
                        )
                    )
                for device in config.devices:
                    # Preserve deliberately restricted legacy devices. Devices
                    # that already had both action and pointer input were using
                    # the old default trust level and can receive the new input
                    # permission during the schema upgrade.
                    previously_trusted_for_input = {
                        Permission.ACTION_EXECUTE,
                        Permission.INPUT_POINTER,
                    }.issubset(device.permissions)
                    if (
                        previously_trusted_for_input
                        and Permission.INPUT_KEYBOARD not in device.permissions
                    ):
                        device.permissions.append(Permission.INPUT_KEYBOARD)
                config.schema_version = 2
                migrated = True
            if config.schema_version < 3:
                # Pydantic has already generated the stable service UUID for
                # legacy files; saving schema 3 makes it persistent.
                config.schema_version = 3
                migrated = True
            if config.schema_version < 4:
                # Schema 4 stores optional per-device 12-column workspace
                # placements. Existing devices intentionally begin without an
                # override and receive a deterministic layout at bootstrap.
                config.schema_version = 4
                migrated = True
            if config.schema_version < 5:
                # Schema 5 separates a portable default layout from device
                # registrations. Use the most recently seen device as the
                # source so existing free-form layouts survive the upgrade.
                for device in sorted(
                    config.devices,
                    key=lambda item: item.last_seen_at,
                    reverse=True,
                ):
                    for workspace_id, layout in device.workspace_layouts.items():
                        config.workspace_layouts.setdefault(workspace_id, layout)
                config.schema_version = 5
                migrated = True
            if config.schema_version < 6:
                upgrade_factory_labels(config)
                config.schema_version = 6
                migrated = True
            if migrated:
                self._config = config
                self._save_locked()
            return config
        except Exception as exc:
            backup = self.config_path.with_suffix(".invalid.json")
            try:
                os.replace(self.config_path, backup)
            except OSError:
                pass
            config = build_default_config()
            self._config = config
            self._save_locked()
            raise RuntimeError(
                f"Invalid configuration was moved to {backup}: {exc}"
            ) from exc

    def _save_locked(self) -> None:
        payload = json.dumps(
            self._config.model_dump(mode="json"),
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
        with NamedTemporaryFile(
            "w", encoding="utf-8", dir=self.data_dir, delete=False, prefix="config-", suffix=".tmp"
        ) as tmp:
            tmp.write(payload)
            tmp.flush()
            os.fsync(tmp.fileno())
            temp_name = tmp.name
        os.replace(temp_name, self.config_path)
