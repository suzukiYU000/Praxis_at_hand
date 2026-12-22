from __future__ import annotations

from .models import ActionPreset, AppConfig, Component, Profile, ServerSettings, Workspace


def build_default_config() -> AppConfig:
    presets = [
        ActionPreset(id="action_rotate_next", name="Switch app", action_type="app.rotate", config={"direction": "next"}),
        ActionPreset(id="action_screenshot", name="Screenshot", action_type="screenshot.take", config={"filename_prefix": "screenshot", "save_directory": "share"}),
        ActionPreset(id="action_media", name="Play / Pause", action_type="media.play_pause"),
        ActionPreset(id="action_mute", name="Mute", action_type="audio.mute_toggle"),
        ActionPreset(id="action_volume_down", name="Volume −5%", action_type="audio.volume_delta", config={"delta": -5}),
        ActionPreset(id="action_volume_up", name="Volume +5%", action_type="audio.volume_delta", config={"delta": 5}),
        ActionPreset(id="action_volume_set", name="Volume", action_type="audio.volume_set"),
        ActionPreset(id="action_record", name="Start / Stop recording", action_type="recording.toggle"),
        ActionPreset(id="action_window_left", name="Snap left", action_type="window.command", config={"command": "left"}),
        ActionPreset(id="action_window_right", name="Snap right", action_type="window.command", config={"command": "right"}),
        ActionPreset(id="action_window_max", name="Maximize", action_type="window.command", config={"command": "maximize"}),
        ActionPreset(id="action_window_min", name="Minimize", action_type="window.command", config={"command": "minimize"}),
        ActionPreset(id="action_desktop_prev", name="Previous desktop", action_type="desktop.switch", config={"direction": "previous"}),
        ActionPreset(id="action_desktop_next", name="Next desktop", action_type="desktop.switch", config={"direction": "next"}),
        ActionPreset(id="action_lock", name="Lock PC", action_type="pc.lock"),
    ]

    desktop_profile = Profile(
        id="profile_desktop",
        name="Desktop",
        workspaces=[
            Workspace(
                id="workspace_quick",
                name="Quick",
                icon="square.grid.2x2",
                components=[
                    Component(type="button", label="Switch app", icon="rectangle.on.rectangle", config={"action_preset_id": "action_rotate_next", "interaction": "tap"}),
                    Component(type="button", label="Screenshot", icon="camera", config={"action_preset_id": "action_screenshot", "interaction": "tap"}),
                    Component(type="button", label="Play / Pause", icon="playpause", config={"action_preset_id": "action_media", "interaction": "tap"}),
                    Component(type="button", label="Mute", icon="speaker.slash", config={"action_preset_id": "action_mute", "interaction": "toggle"}),
                    Component(type="button", label="Volume down", icon="speaker.wave.1", config={"action_preset_id": "action_volume_down", "interaction": "tap"}),
                    Component(type="button", label="Volume up", icon="speaker.wave.3", config={"action_preset_id": "action_volume_up", "interaction": "tap"}),
                    Component(type="button", label="Record", icon="record.circle", config={"action_preset_id": "action_record", "interaction": "toggle"}),
                    Component(type="button", label="Lock PC", icon="lock", config={"action_preset_id": "action_lock", "interaction": "long_press", "hold_ms": 800}),
                    Component(type="feedback", label="Activity", size="full"),
                ],
            ),
            Workspace(
                id="workspace_pointer",
                name="Trackpad",
                icon="hand.point.up.left",
                components=[
                    Component(type="touchpad", label="Trackpad", size="full"),
                    Component(type="feedback", label="Activity", size="full"),
                ],
            ),
            Workspace(
                id="workspace_keyboard",
                name="Keyboard",
                icon="keyboard",
                components=[
                    Component(id="component_keyboard", type="keyboard", label="Keyboard", size="full"),
                ],
            ),
            Workspace(
                id="workspace_windows",
                name="Windows",
                icon="macwindow.on.rectangle",
                components=[
                    Component(type="button", label="Left", icon="rectangle.lefthalf.inset.filled", config={"action_preset_id": "action_window_left", "interaction": "tap"}),
                    Component(type="button", label="Right", icon="rectangle.righthalf.inset.filled", config={"action_preset_id": "action_window_right", "interaction": "tap"}),
                    Component(type="button", label="Maximize", icon="arrow.up.left.and.arrow.down.right", config={"action_preset_id": "action_window_max", "interaction": "tap"}),
                    Component(type="button", label="Minimize", icon="minus.rectangle", config={"action_preset_id": "action_window_min", "interaction": "tap"}),
                    Component(type="button", label="Previous desktop", icon="arrow.left", config={"action_preset_id": "action_desktop_prev", "interaction": "tap"}),
                    Component(type="button", label="Next desktop", icon="arrow.right", config={"action_preset_id": "action_desktop_next", "interaction": "tap"}),
                    Component(type="feedback", label="Activity", size="full"),
                ],
            ),
        ],
    )

    utility_profile = Profile(
        id="profile_utility",
        name="Tools",
        workspaces=[
            Workspace(
                id="workspace_controls",
                name="Controls",
                icon="slider.horizontal.3",
                components=[
                    Component(type="slider", label="Volume", icon="speaker.wave.2", size="full", config={"action_preset_id": "action_volume_set", "min": 0, "max": 100, "step": 1, "value": 50}),
                    Component(type="dial", label="Volume dial", icon="dial.medium", size="large", config={"action_preset_id": "action_volume_set", "min": 0, "max": 100, "step": 1, "value": 50}),
                    Component(type="feedback", label="Activity", size="full"),
                ],
            ),
            Workspace(
                id="workspace_transfer",
                name="Transfer",
                icon="arrow.left.arrow.right",
                components=[
                    Component(type="transfer", label="Clipboard and files", size="full"),
                    Component(type="feedback", label="Activity", size="full"),
                ],
            ),
            Workspace(
                id="workspace_motion",
                name="Motion",
                icon="gyroscope",
                components=[
                    Component(type="joystick", label="Joystick", size="full", config={"deadzone": 0.08, "rate_hz": 30}),
                    Component(type="sensor", label="Motion sensors", size="full", config={"rate_hz": 30, "source": "orientation"}),
                    Component(type="feedback", label="Activity", size="full"),
                ],
            ),
        ],
    )

    return AppConfig(
        server=ServerSettings(),
        action_presets=presets,
        profiles=[desktop_profile, utility_profile],
    )


def upgrade_factory_labels(config: AppConfig) -> None:
    """Match previous factory names only within the original profile and control."""
    labels = {
        "次のアプリ": "Switch app", "スクリーンショット": "Screenshot",
        "再生／一時停止": "Play / Pause", "ミュート": "Mute",
        "音量 −5%": "Volume −5%", "音量 +5%": "Volume +5%", "音量": "Volume",
        "録画開始／停止": "Start / Stop recording", "左に配置": "Snap left",
        "右に配置": "Snap right", "最大化": "Maximize", "最小化": "Minimize",
        "前のデスクトップ": "Previous desktop", "次のデスクトップ": "Next desktop",
        "PCをロック": "Lock PC", "デスクトップ": "Desktop", "クイック": "Quick",
        "音量 −": "Volume down", "音量 ＋": "Volume up", "録画": "Record",
        "状態": "Activity", "トラックパッド": "Trackpad", "キーボード": "Keyboard",
        "ウィンドウ": "Windows", "左": "Left", "右": "Right", "ユーティリティ": "Tools",
        "コントロール": "Controls", "音量ダイヤル": "Volume dial", "受け渡し": "Transfer",
        "クリップボード／ファイル": "Clipboard and files", "センサー": "Motion",
        "ジョイスティック": "Joystick", "端末センサー": "Motion sensors",
    }
    defaults = build_default_config()
    preset_names = {(p.id, p.action_type): p.name for p in defaults.action_presets}
    for preset in config.action_presets:
        if labels.get(preset.name) == preset_names.get((preset.id, preset.action_type), ""):
            preset.name = labels[preset.name]

    def control_key(component: Component) -> tuple[str, str]:
        return component.type, str(component.config.get("action_preset_id", ""))

    for profile in config.profiles:
        original = defaults.find_profile(profile.id)
        if original is None:
            continue
        if labels.get(profile.name) == original.name:
            profile.name = original.name
        workspaces = {w.id: w for w in original.workspaces}
        for workspace in profile.workspaces:
            reference = workspaces.get(workspace.id)
            if reference is None:
                continue
            if labels.get(workspace.name) == reference.name:
                workspace.name = reference.name
            controls = {control_key(c): c.label for c in reference.components}
            for component in workspace.components:
                target = controls.get(control_key(component))
                if target and labels.get(component.label) == target:
                    component.label = target
                if (component.type == "keyboard" and component.config.get("placeholder")
                        == "PCの入力欄を選択してから、ここに入力"):
                    component.config["placeholder"] = "Select a text field on your PC first"
