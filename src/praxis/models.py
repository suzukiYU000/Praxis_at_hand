from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from math import isfinite
from typing import Any, Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, Field, field_validator, model_validator


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid4().hex[:12]}"


class Permission(str, Enum):
    DISPLAY_VIEW = "display.view"
    ACTION_EXECUTE = "action.execute"
    INPUT_POINTER = "input.pointer"
    INPUT_KEYBOARD = "input.keyboard"
    CLIPBOARD_READ = "clipboard.read"
    CLIPBOARD_WRITE = "clipboard.write"
    FILE_UPLOAD = "file.upload"
    FILE_DOWNLOAD = "file.download"
    SENSOR_STREAM = "sensor.stream"
    JOYSTICK_STREAM = "joystick.stream"


DEFAULT_PERMISSIONS = [
    Permission.ACTION_EXECUTE,
    Permission.INPUT_POINTER,
    Permission.INPUT_KEYBOARD,
    Permission.CLIPBOARD_READ,
    Permission.CLIPBOARD_WRITE,
    Permission.FILE_UPLOAD,
    Permission.FILE_DOWNLOAD,
    Permission.SENSOR_STREAM,
    Permission.JOYSTICK_STREAM,
]

WORKSPACE_GRID_COLUMNS = 12
MAX_WORKSPACE_GRID_ROWS = 1_000


class ComponentPlacement(BaseModel):
    component_id: str = Field(strict=True, min_length=1, max_length=120)
    column: int = Field(strict=True, ge=0, lt=WORKSPACE_GRID_COLUMNS)
    row: int = Field(strict=True, ge=0, lt=MAX_WORKSPACE_GRID_ROWS)
    column_span: int = Field(strict=True, ge=1, le=WORKSPACE_GRID_COLUMNS)
    row_span: int = Field(strict=True, ge=1, le=12)

    @model_validator(mode="after")
    def remain_inside_grid(self) -> ComponentPlacement:
        if self.column + self.column_span > WORKSPACE_GRID_COLUMNS:
            raise ValueError("component placement exceeds the workspace grid")
        return self

    def overlaps(self, other: ComponentPlacement) -> bool:
        return (
            self.column < other.column + other.column_span
            and other.column < self.column + self.column_span
            and self.row < other.row + other.row_span
            and other.row < self.row + self.row_span
        )


class WorkspaceLayout(BaseModel):
    columns: Literal[12] = WORKSPACE_GRID_COLUMNS
    placements: list[ComponentPlacement] = Field(default_factory=list, max_length=200)

    @model_validator(mode="after")
    def reject_duplicates_and_overlap(self) -> WorkspaceLayout:
        component_ids = [item.component_id for item in self.placements]
        if len(component_ids) != len(set(component_ids)):
            raise ValueError("workspace layout contains duplicate component IDs")
        for index, placement in enumerate(self.placements):
            if any(placement.overlaps(other) for other in self.placements[index + 1 :]):
                raise ValueError("workspace layout components overlap")
        return self


class ServerSettings(BaseModel):
    display_name: str = "Praxis"
    local_hostname: str = Field(default_factory=lambda: f"praxis-{uuid4().hex[:8]}")
    preferred_advertise_host: str | None = None
    transfer_directory: str = "share"
    max_upload_mb: int = Field(default=100, ge=1, le=2048)
    session_ttl_hours: int = Field(default=168, ge=1, le=24 * 365)
    allow_privileged_scripts: bool = False
    hide_unsupported_mobile_components: bool = True
    bluetooth_enabled: bool = True
    bluetooth_service_uuid: str = Field(default_factory=lambda: str(uuid4()))

    @field_validator("local_hostname")
    @classmethod
    def validate_local_hostname(cls, value: str) -> str:
        cleaned = value.strip().lower().removesuffix(".local")
        if not cleaned or len(cleaned) > 63:
            raise ValueError("local_hostname must contain 1 to 63 characters")
        if cleaned[0] == "-" or cleaned[-1] == "-":
            raise ValueError("local_hostname cannot start or end with a hyphen")
        if any(not (char.isascii() and (char.isalnum() or char == "-")) for char in cleaned):
            raise ValueError("local_hostname may contain only ASCII letters, digits, and hyphens")
        return cleaned

    @field_validator("bluetooth_service_uuid")
    @classmethod
    def validate_bluetooth_service_uuid(cls, value: str) -> str:
        return str(UUID(value))

class Device(BaseModel):
    id: str = Field(default_factory=lambda: new_id("device"))
    name: str = "Mobile device"
    platform: str = "unknown"
    user_agent: str = ""
    secret_hash: str
    # Only a native TLS pairing can establish this, never a client platform string.
    native_wifi_registration: bool = False
    # Separate, revocable Watch credential; never the phone's device secret.
    watch_secret_hash: str | None = None
    mail_share_hash: str | None = None
    watch_preset_ids: list[str] = Field(default_factory=list)
    enabled: bool = True
    permissions: list[Permission] = Field(default_factory=lambda: list(DEFAULT_PERMISSIONS))
    allowed_profile_ids: list[str] = Field(default_factory=list)
    active_profile_id: str | None = None
    workspace_layouts: dict[str, WorkspaceLayout] = Field(default_factory=dict)
    paired_at: str = Field(default_factory=utc_now_iso)
    last_seen_at: str = Field(default_factory=utc_now_iso)


class ActionPreset(BaseModel):
    id: str = Field(default_factory=lambda: new_id("action"))
    name: str
    action_type: str
    config: dict[str, Any] = Field(default_factory=dict)
    privileged: bool = False
    enabled: bool = True


ComponentType = Literal[
    "button",
    "touchpad",
    "keyboard",
    "slider",
    "dial",
    "transfer",
    "joystick",
    "sensor",
    "feedback",
]


class Component(BaseModel):
    id: str = Field(default_factory=lambda: new_id("component"))
    type: ComponentType
    label: str = ""
    icon: str = ""
    size: Literal["small", "medium", "large", "wide", "full"] = "medium"
    config: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_component_config(self) -> Component:
        if self.type in {"button", "slider", "dial"} and not self.config.get("action_preset_id"):
            raise ValueError(f"{self.type} component requires config.action_preset_id")
        if self.type == "touchpad":
            self.config.setdefault("sensitivity", 1.0)
            self.config.setdefault("acceleration", 0.15)
            self.config.setdefault("scroll_sensitivity", 1.0)
            self.config.setdefault("tap_to_click", True)
            self.config.setdefault("two_finger_tap_right_click", True)
            self.config.setdefault("hold_to_drag_ms", 320)
            interpolation_ms = float(self.config.setdefault("interpolation_ms", 8))
            if not isfinite(interpolation_ms) or not 0 <= interpolation_ms <= 32:
                raise ValueError("touchpad interpolation_ms must be between 0 and 32")
            self.config["interpolation_ms"] = interpolation_ms
            inertia_delay_ms = float(self.config.setdefault("inertia_delay_ms", 24))
            if not isfinite(inertia_delay_ms) or not 4 <= inertia_delay_ms <= 64:
                raise ValueError("touchpad inertia_delay_ms must be between 4 and 64")
            self.config["inertia_delay_ms"] = inertia_delay_ms
            inertia_ms = float(self.config.setdefault("inertia_ms", 96))
            if not isfinite(inertia_ms) or not 0 <= inertia_ms <= 200:
                raise ValueError("touchpad inertia_ms must be between 0 and 200")
            self.config["inertia_ms"] = inertia_ms
            rotation = int(self.config.setdefault("rotation_degrees", 0))
            if rotation not in {0, 90, 180, 270}:
                raise ValueError("touchpad rotation_degrees must be 0, 90, 180, or 270")
            self.config["rotation_degrees"] = rotation
        if self.type == "keyboard":
            self.config.setdefault("placeholder", "Select a text field on your PC first")
        if self.type in {"slider", "dial"}:
            minimum = float(self.config.setdefault("min", 0.0))
            maximum = float(self.config.setdefault("max", 100.0))
            if maximum <= minimum:
                raise ValueError("control max must be greater than min")
            self.config.setdefault("step", 1.0)
            self.config.setdefault("value", minimum)
            self.config.setdefault("send_mode", "throttled")
            haptic_frequency = float(self.config.setdefault("haptic_frequency_hz", 8))
            self.config["haptic_frequency_hz"] = max(0.0, min(20.0, haptic_frequency))
            self.config.setdefault("haptic_step", self.config["step"])
        if self.type == "joystick":
            self.config.setdefault("deadzone", 0.08)
            self.config.setdefault("rate_hz", 30)
            self.config.setdefault("spring_return", True)
            self.config.setdefault("output", "pointer")
            self.config.setdefault("pointer_speed", 600)
            self.config.setdefault("pointer_curve", 1.4)
        if self.type == "sensor":
            self.config.setdefault("rate_hz", 30)
            self.config.setdefault("source", "orientation")
        if self.type == "feedback":
            self.config.setdefault("max_items", 5)
        return self


class Workspace(BaseModel):
    id: str = Field(default_factory=lambda: new_id("workspace"))
    name: str
    icon: str = "circle.grid.2x2"
    components: list[Component] = Field(default_factory=list)


class Profile(BaseModel):
    id: str = Field(default_factory=lambda: new_id("profile"))
    name: str
    workspaces: list[Workspace] = Field(default_factory=list)

    @field_validator("workspaces")
    @classmethod
    def ensure_workspace_ids_unique(cls, value: list[Workspace]) -> list[Workspace]:
        ids = [item.id for item in value]
        if len(ids) != len(set(ids)):
            raise ValueError("workspace IDs must be unique within a profile")
        return value


class ShortcutPin(BaseModel, extra="forbid", strict=True):
    id: str = Field(min_length=1, max_length=120)
    label: str = Field(default="", max_length=80)

    @field_validator("label")
    @classmethod
    def clean_label(cls, value: str) -> str:
        if not value.isprintable() and value:
            raise ValueError("Invalid shortcut label.")
        return value.strip()


class AppConfig(BaseModel):
    schema_version: int = 6
    server: ServerSettings = Field(default_factory=ServerSettings)
    # The QR-installed iPhone shortcut has no Device, session or control rights.
    mail_iphone_hash: str | None = None
    devices: list[Device] = Field(default_factory=list)
    action_presets: list[ActionPreset] = Field(default_factory=list)
    desktop_shortcuts: list[ShortcutPin] = Field(default_factory=list, max_length=6)
    profiles: list[Profile] = Field(default_factory=list)
    workspace_layouts: dict[str, WorkspaceLayout] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_references(self) -> AppConfig:
        preset_ids = [item.id for item in self.action_presets]
        if len(preset_ids) != len(set(preset_ids)):
            raise ValueError("action preset IDs must be unique")
        profile_ids = [item.id for item in self.profiles]
        if len(profile_ids) != len(set(profile_ids)):
            raise ValueError("profile IDs must be unique")

        preset_set = set(preset_ids)
        workspace_ids: set[str] = set()
        workspace_component_ids: dict[str, set[str]] = {}
        component_ids: set[str] = set()
        for profile in self.profiles:
            for workspace in profile.workspaces:
                if workspace.name == "タッチパッド":
                    workspace.name = "トラックパッド"
                if workspace.id in workspace_ids:
                    raise ValueError("workspace IDs must be globally unique")
                workspace_ids.add(workspace.id)
                workspace_component_ids[workspace.id] = {
                    component.id for component in workspace.components
                }
                for component in workspace.components:
                    if component.type == "touchpad" and component.label == "タッチパッド":
                        component.label = "トラックパッド"
                    if component.id in component_ids:
                        raise ValueError("component IDs must be globally unique")
                    component_ids.add(component.id)
                    preset_id = component.config.get("action_preset_id")
                    if preset_id and preset_id not in preset_set:
                        raise ValueError(
                            f"component {component.id} references unknown action preset {preset_id}"
                        )

        profile_set = set(profile_ids)
        device_ids = [item.id for item in self.devices]
        if len(device_ids) != len(set(device_ids)):
            raise ValueError("device IDs must be unique")
        cleaned_shared_layouts: dict[str, WorkspaceLayout] = {}
        for workspace_id, layout in self.workspace_layouts.items():
            valid_component_ids = workspace_component_ids.get(workspace_id)
            if valid_component_ids is None:
                continue
            placements = [
                placement
                for placement in layout.placements
                if placement.component_id in valid_component_ids
            ]
            cleaned_shared_layouts[workspace_id] = WorkspaceLayout(placements=placements)
        self.workspace_layouts = cleaned_shared_layouts

        for device in self.devices:
            unknown = set(device.allowed_profile_ids) - profile_set
            if unknown:
                raise ValueError(f"device {device.id} references unknown profiles: {sorted(unknown)}")
            if device.active_profile_id and device.active_profile_id not in profile_set:
                raise ValueError(f"device {device.id} has unknown active profile")
            if device.active_profile_id and device.active_profile_id not in device.allowed_profile_ids:
                raise ValueError(f"device {device.id} has an active profile that is not allowed")
            cleaned_layouts: dict[str, WorkspaceLayout] = {}
            for workspace_id, layout in device.workspace_layouts.items():
                component_ids = workspace_component_ids.get(workspace_id)
                if component_ids is None:
                    continue
                placements = [
                    placement
                    for placement in layout.placements
                    if placement.component_id in component_ids
                ]
                cleaned_layouts[workspace_id] = WorkspaceLayout(placements=placements)
            device.workspace_layouts = cleaned_layouts
        return self

    def find_device(self, device_id: str) -> Device | None:
        return next((item for item in self.devices if item.id == device_id), None)

    def find_profile(self, profile_id: str) -> Profile | None:
        return next((item for item in self.profiles if item.id == profile_id), None)

    def find_preset(self, preset_id: str) -> ActionPreset | None:
        return next((item for item in self.action_presets if item.id == preset_id), None)


class PairRequest(BaseModel):
    pair_token: str
    device_name: str = "Mobile device"
    platform: str = "unknown"
    user_agent: str = ""


class ResumeRequest(BaseModel):
    device_id: str
    device_secret: str
    pair_token: str | None = None


class SessionResponse(BaseModel):
    device_id: str
    device_secret: str | None = None
    session_token: str
    expires_at: str
    bootstrap: dict[str, Any] | None = None


class ActionResult(BaseModel):
    request_id: str | None = None
    status: Literal["ok", "error", "unsupported", "question"]
    message: str
    state: dict[str, Any] = Field(default_factory=dict)
    state_quality: Literal["observed", "assumed", "unknown", "best_effort"] = "unknown"
    question: dict[str, Any] | None = None
