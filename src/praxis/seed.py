from __future__ import annotations

from .models import ActionPreset, AppConfig, Component, Profile, ServerSettings, Workspace


def build_default_config() -> AppConfig:
    presets = [
        ActionPreset(id="action_rotate_next", name="次のアプリ", action_type="app.rotate", config={"direction": "next"}),
        ActionPreset(id="action_screenshot", name="スクリーンショット", action_type="screenshot.take", config={"filename_prefix": "screenshot", "save_directory": "share"}),
        ActionPreset(id="action_media", name="再生／一時停止", action_type="media.play_pause"),
        ActionPreset(id="action_mute", name="ミュート", action_type="audio.mute_toggle"),
        ActionPreset(id="action_volume_down", name="音量 −5%", action_type="audio.volume_delta", config={"delta": -5}),
        ActionPreset(id="action_volume_up", name="音量 +5%", action_type="audio.volume_delta", config={"delta": 5}),
        ActionPreset(id="action_volume_set", name="音量", action_type="audio.volume_set"),
        ActionPreset(id="action_record", name="録画開始／停止", action_type="recording.toggle"),
        ActionPreset(id="action_window_left", name="左に配置", action_type="window.command", config={"command": "left"}),
        ActionPreset(id="action_window_right", name="右に配置", action_type="window.command", config={"command": "right"}),
        ActionPreset(id="action_window_max", name="最大化", action_type="window.command", config={"command": "maximize"}),
        ActionPreset(id="action_window_min", name="最小化", action_type="window.command", config={"command": "minimize"}),
        ActionPreset(id="action_desktop_prev", name="前のデスクトップ", action_type="desktop.switch", config={"direction": "previous"}),
        ActionPreset(id="action_desktop_next", name="次のデスクトップ", action_type="desktop.switch", config={"direction": "next"}),
        ActionPreset(id="action_lock", name="PCをロック", action_type="pc.lock"),
    ]

    desktop_profile = Profile(
        id="profile_desktop",
        name="デスクトップ",
        workspaces=[
            Workspace(
                id="workspace_quick",
                name="クイック",
                icon="square.grid.2x2",
                components=[
                    Component(type="button", label="次のアプリ", icon="rectangle.on.rectangle", config={"action_preset_id": "action_rotate_next", "interaction": "tap"}),
                    Component(type="button", label="スクリーンショット", icon="camera", config={"action_preset_id": "action_screenshot", "interaction": "tap"}),
                    Component(type="button", label="再生／一時停止", icon="playpause", config={"action_preset_id": "action_media", "interaction": "tap"}),
                    Component(type="button", label="ミュート", icon="speaker.slash", config={"action_preset_id": "action_mute", "interaction": "toggle"}),
                    Component(type="button", label="音量 −", icon="speaker.wave.1", config={"action_preset_id": "action_volume_down", "interaction": "tap"}),
                    Component(type="button", label="音量 ＋", icon="speaker.wave.3", config={"action_preset_id": "action_volume_up", "interaction": "tap"}),
                    Component(type="button", label="録画", icon="record.circle", config={"action_preset_id": "action_record", "interaction": "toggle"}),
                    Component(type="button", label="PCをロック", icon="lock", config={"action_preset_id": "action_lock", "interaction": "long_press", "hold_ms": 800}),
                    Component(type="feedback", label="状態", size="full"),
                ],
            ),
            Workspace(
                id="workspace_pointer",
                name="トラックパッド",
                icon="hand.point.up.left",
                components=[
                    Component(type="touchpad", label="トラックパッド", size="full"),
                    Component(type="feedback", label="状態", size="full"),
                ],
            ),
            Workspace(
                id="workspace_keyboard",
                name="キーボード",
                icon="keyboard",
                components=[
                    Component(id="component_keyboard", type="keyboard", label="キーボード", size="full"),
                ],
            ),
            Workspace(
                id="workspace_windows",
                name="ウィンドウ",
                icon="macwindow.on.rectangle",
                components=[
                    Component(type="button", label="左", icon="rectangle.lefthalf.inset.filled", config={"action_preset_id": "action_window_left", "interaction": "tap"}),
                    Component(type="button", label="右", icon="rectangle.righthalf.inset.filled", config={"action_preset_id": "action_window_right", "interaction": "tap"}),
                    Component(type="button", label="最大化", icon="arrow.up.left.and.arrow.down.right", config={"action_preset_id": "action_window_max", "interaction": "tap"}),
                    Component(type="button", label="最小化", icon="minus.rectangle", config={"action_preset_id": "action_window_min", "interaction": "tap"}),
                    Component(type="button", label="前のデスクトップ", icon="arrow.left", config={"action_preset_id": "action_desktop_prev", "interaction": "tap"}),
                    Component(type="button", label="次のデスクトップ", icon="arrow.right", config={"action_preset_id": "action_desktop_next", "interaction": "tap"}),
                    Component(type="feedback", label="状態", size="full"),
                ],
            ),
        ],
    )

    utility_profile = Profile(
        id="profile_utility",
        name="ユーティリティ",
        workspaces=[
            Workspace(
                id="workspace_controls",
                name="コントロール",
                icon="slider.horizontal.3",
                components=[
                    Component(type="slider", label="音量", icon="speaker.wave.2", size="full", config={"action_preset_id": "action_volume_set", "min": 0, "max": 100, "step": 1, "value": 50}),
                    Component(type="dial", label="音量ダイヤル", icon="dial.medium", size="large", config={"action_preset_id": "action_volume_set", "min": 0, "max": 100, "step": 1, "value": 50}),
                    Component(type="feedback", label="状態", size="full"),
                ],
            ),
            Workspace(
                id="workspace_transfer",
                name="受け渡し",
                icon="arrow.left.arrow.right",
                components=[
                    Component(type="transfer", label="クリップボード／ファイル", size="full"),
                    Component(type="feedback", label="状態", size="full"),
                ],
            ),
            Workspace(
                id="workspace_motion",
                name="センサー",
                icon="gyroscope",
                components=[
                    Component(type="joystick", label="ジョイスティック", size="full", config={"deadzone": 0.08, "rate_hz": 30}),
                    Component(type="sensor", label="端末センサー", size="full", config={"rate_hz": 30, "source": "orientation"}),
                    Component(type="feedback", label="状態", size="full"),
                ],
            ),
        ],
    )

    return AppConfig(
        server=ServerSettings(),
        action_presets=presets,
        profiles=[desktop_profile, utility_profile],
    )
