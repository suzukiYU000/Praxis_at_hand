from __future__ import annotations

from typing import Any

from .models import Permission

ACTION_CATALOG: list[dict[str, Any]] = [
    {
        "type": "app.launch",
        "name": "Launch app",
        "capability": "app_launch",
        "permission": Permission.ACTION_EXECUTE,
        "fields": [
            {"key": "application_id", "label": "Installed app", "kind": "application"},
            {"key": "command", "label": "Custom command or app path", "kind": "text"},
            {"key": "arguments", "label": "Arguments (one per line)", "kind": "lines"},
        ],
    },
    {
        "type": "app.rotate",
        "name": "Switch app",
        "capability": "app_rotation",
        "permission": Permission.ACTION_EXECUTE,
        "fields": [
            {
                "key": "direction",
                "label": "Direction",
                "kind": "select",
                "options": [
                    {"value": "next", "label": "Next"},
                    {"value": "previous", "label": "Previous"},
                ],
                "default": "next",
            }
        ],
    },
    {
        "type": "url.open",
        "name": "Open URL",
        "capability": "url_open",
        "permission": Permission.ACTION_EXECUTE,
        "fields": [{"key": "url", "label": "URL", "kind": "url", "required": True}],
    },
    {
        "type": "path.open",
        "name": "Open file or folder",
        "capability": "path_open",
        "permission": Permission.ACTION_EXECUTE,
        "fields": [{"key": "path", "label": "Path", "kind": "text", "required": True}],
    },
    {
        "type": "text.type",
        "name": "Type saved text",
        "capability": "keyboard_input",
        "permission": Permission.ACTION_EXECUTE,
        "fields": [
            {"key": "text", "label": "Text", "kind": "textarea", "required": True},
            {"key": "interval", "label": "Key interval (seconds)", "kind": "number", "default": 0.0},
        ],
    },
    {
        "type": "screenshot.take",
        "name": "Screenshot",
        "capability": "screenshot",
        "permission": Permission.ACTION_EXECUTE,
        "fields": [
            {
                "key": "filename_prefix",
                "label": "File name prefix",
                "kind": "text",
                "default": "screenshot",
                "help": "Date, time and .png are added automatically.",
            },
            {
                "key": "save_directory",
                "label": "Save screenshots to",
                "kind": "text",
                "default": "share",
                "help": "Relative paths start in the Praxis project folder. Use share to make screenshots available on your phone.",
            },
        ],
    },
    {
        "type": "recording.toggle",
        "name": "Start or stop recording",
        "capability": "screen_recording",
        "permission": Permission.ACTION_EXECUTE,
        "fields": [
            {"key": "start_command", "label": "Start command (optional)", "kind": "text"},
            {"key": "start_arguments", "label": "Start arguments (one per line)", "kind": "lines"},
            {"key": "stop_command", "label": "Stop command (optional)", "kind": "text"},
            {"key": "stop_arguments", "label": "Stop arguments (one per line)", "kind": "lines"},
            {"key": "shell", "label": "Run in shell", "kind": "boolean", "default": False},
        ],
    },
    {
        "type": "audio.volume_delta",
        "name": "Change volume",
        "capability": "audio_control",
        "permission": Permission.ACTION_EXECUTE,
        "fields": [
            {"key": "delta", "label": "Change (%)", "kind": "number", "default": 5, "required": True}
        ],
    },
    {
        "type": "audio.volume_set",
        "name": "Set volume",
        "capability": "audio_control",
        "permission": Permission.ACTION_EXECUTE,
        "fields": [],
        "accepts_value": True,
    },
    {
        "type": "audio.mute_toggle",
        "name": "Mute or unmute",
        "capability": "audio_control",
        "permission": Permission.ACTION_EXECUTE,
        "fields": [],
    },
    {
        "type": "media.play_pause",
        "name": "Play or pause",
        "capability": "media_control",
        "permission": Permission.ACTION_EXECUTE,
        "fields": [],
    },
    {
        "type": "window.command",
        "name": "Control window",
        "capability": "window_management",
        "permission": Permission.ACTION_EXECUTE,
        "fields": [
            {
                "key": "command",
                "label": "Action",
                "kind": "select",
                "required": True,
                "options": [
                    {"value": "maximize", "label": "Maximize"},
                    {"value": "minimize", "label": "Minimize"},
                    {"value": "left", "label": "Snap left"},
                    {"value": "right", "label": "Snap right"},
                ],
            }
        ],
    },
    {
        "type": "desktop.switch",
        "name": "Switch desktop",
        "capability": "virtual_desktop",
        "permission": Permission.ACTION_EXECUTE,
        "fields": [
            {
                "key": "direction",
                "label": "Direction",
                "kind": "select",
                "default": "next",
                "options": [
                    {"value": "next", "label": "Next"},
                    {"value": "previous", "label": "Previous"},
                ],
            }
        ],
    },
    {
        "type": "pc.lock",
        "name": "Lock PC",
        "capability": "pc_lock",
        "permission": Permission.ACTION_EXECUTE,
        "fields": [],
        "dangerous": True,
    },
    {
        "type": "script.run",
        "name": "Run saved script",
        "capability": "script_execution",
        "permission": Permission.ACTION_EXECUTE,
        "fields": [
            {"key": "script_file", "label": "Local .sh file", "kind": "script"},
            {"key": "command", "label": "Custom command", "kind": "text"},
            {"key": "arguments", "label": "Arguments (one per line)", "kind": "lines"},
            {"key": "working_directory", "label": "Working directory", "kind": "text"},
            {"key": "run_in_terminal", "label": "Run in terminal", "kind": "boolean", "default": False},
            {"key": "keep_terminal_open", "label": "Keep terminal open", "kind": "boolean", "default": False},
            {"key": "shell", "label": "Run in shell", "kind": "boolean", "default": False},
            {"key": "wait", "label": "Wait for completion", "kind": "boolean", "default": False},
        ],
    },
]


CATALOG_BY_TYPE = {entry["type"]: entry for entry in ACTION_CATALOG}
