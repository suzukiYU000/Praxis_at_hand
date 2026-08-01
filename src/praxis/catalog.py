from __future__ import annotations

from typing import Any

from .models import Permission

ACTION_CATALOG: list[dict[str, Any]] = [
    {
        "type": "app.launch",
        "name": "アプリを起動",
        "capability": "app_launch",
        "permission": Permission.ACTION_EXECUTE,
        "fields": [
            {"key": "application_id", "label": "PC内のアプリから選択", "kind": "application"},
            {"key": "command", "label": "候補にない場合のコマンド／アプリのパス", "kind": "text"},
            {"key": "arguments", "label": "引数（1行に1つ）", "kind": "lines"},
        ],
    },
    {
        "type": "app.rotate",
        "name": "起動済みアプリを変更（ローテーション）",
        "capability": "app_rotation",
        "permission": Permission.ACTION_EXECUTE,
        "fields": [
            {
                "key": "direction",
                "label": "方向",
                "kind": "select",
                "options": [
                    {"value": "next", "label": "次へ"},
                    {"value": "previous", "label": "前へ"},
                ],
                "default": "next",
            }
        ],
    },
    {
        "type": "url.open",
        "name": "URLを開く",
        "capability": "url_open",
        "permission": Permission.ACTION_EXECUTE,
        "fields": [{"key": "url", "label": "URL", "kind": "url", "required": True}],
    },
    {
        "type": "path.open",
        "name": "ファイル／フォルダを開く",
        "capability": "path_open",
        "permission": Permission.ACTION_EXECUTE,
        "fields": [{"key": "path", "label": "パス", "kind": "text", "required": True}],
    },
    {
        "type": "text.type",
        "name": "定型文を入力",
        "capability": "keyboard_input",
        "permission": Permission.ACTION_EXECUTE,
        "fields": [
            {"key": "text", "label": "定型文", "kind": "textarea", "required": True},
            {"key": "interval", "label": "文字間隔（秒）", "kind": "number", "default": 0.0},
        ],
    },
    {
        "type": "screenshot.take",
        "name": "スクリーンショットを撮る",
        "capability": "screenshot",
        "permission": Permission.ACTION_EXECUTE,
        "fields": [
            {
                "key": "filename_prefix",
                "label": "ファイル名の接頭辞",
                "kind": "text",
                "default": "screenshot",
                "help": "保存ファイル名の先頭部分です。日時と.pngは自動で追加されます。",
            },
            {
                "key": "save_directory",
                "label": "スクリーンショット保存先",
                "kind": "text",
                "default": "share",
                "help": "相対パスはPraxisプロジェクトを基準にします。既定のshareを指定すると、スマートフォンとの受け渡し一覧にも表示されます。",
            },
        ],
    },
    {
        "type": "recording.toggle",
        "name": "画面録画を開始／停止",
        "capability": "screen_recording",
        "permission": Permission.ACTION_EXECUTE,
        "fields": [
            {"key": "start_command", "label": "開始コマンド（任意）", "kind": "text"},
            {"key": "start_arguments", "label": "開始引数（1行に1つ）", "kind": "lines"},
            {"key": "stop_command", "label": "停止コマンド（任意）", "kind": "text"},
            {"key": "stop_arguments", "label": "停止引数（1行に1つ）", "kind": "lines"},
            {"key": "shell", "label": "シェル経由で実行", "kind": "boolean", "default": False},
        ],
    },
    {
        "type": "audio.volume_delta",
        "name": "音量を変更",
        "capability": "audio_control",
        "permission": Permission.ACTION_EXECUTE,
        "fields": [
            {"key": "delta", "label": "変更量（%）", "kind": "number", "default": 5, "required": True}
        ],
    },
    {
        "type": "audio.volume_set",
        "name": "音量を指定値に設定",
        "capability": "audio_control",
        "permission": Permission.ACTION_EXECUTE,
        "fields": [],
        "accepts_value": True,
    },
    {
        "type": "audio.mute_toggle",
        "name": "ミュート切り替え",
        "capability": "audio_control",
        "permission": Permission.ACTION_EXECUTE,
        "fields": [],
    },
    {
        "type": "media.play_pause",
        "name": "メディア再生／一時停止",
        "capability": "media_control",
        "permission": Permission.ACTION_EXECUTE,
        "fields": [],
    },
    {
        "type": "window.command",
        "name": "ウィンドウを操作",
        "capability": "window_management",
        "permission": Permission.ACTION_EXECUTE,
        "fields": [
            {
                "key": "command",
                "label": "操作",
                "kind": "select",
                "required": True,
                "options": [
                    {"value": "maximize", "label": "最大化"},
                    {"value": "minimize", "label": "最小化"},
                    {"value": "left", "label": "左に配置"},
                    {"value": "right", "label": "右に配置"},
                ],
            }
        ],
    },
    {
        "type": "desktop.switch",
        "name": "仮想デスクトップを変更（ローテーション）",
        "capability": "virtual_desktop",
        "permission": Permission.ACTION_EXECUTE,
        "fields": [
            {
                "key": "direction",
                "label": "方向",
                "kind": "select",
                "default": "next",
                "options": [
                    {"value": "next", "label": "次へ"},
                    {"value": "previous", "label": "前へ"},
                ],
            }
        ],
    },
    {
        "type": "pc.lock",
        "name": "PCをロック",
        "capability": "pc_lock",
        "permission": Permission.ACTION_EXECUTE,
        "fields": [],
        "dangerous": True,
    },
    {
        "type": "script.run",
        "name": "登録済みスクリプトを実行",
        "capability": "script_execution",
        "permission": Permission.ACTION_EXECUTE,
        "fields": [
            {"key": "script_file", "label": "ローカル .sh ファイル", "kind": "script"},
            {"key": "command", "label": "候補にない場合のコマンド", "kind": "text"},
            {"key": "arguments", "label": "引数（1行に1つ）", "kind": "lines"},
            {"key": "working_directory", "label": "作業ディレクトリ", "kind": "text"},
            {"key": "run_in_terminal", "label": "端末を開いて対話実行", "kind": "boolean", "default": False},
            {"key": "keep_terminal_open", "label": "終了後も端末を残す", "kind": "boolean", "default": False},
            {"key": "shell", "label": "シェル経由で実行", "kind": "boolean", "default": False},
            {"key": "wait", "label": "完了を待つ", "kind": "boolean", "default": False},
        ],
    },
]


CATALOG_BY_TYPE = {entry["type"]: entry for entry in ACTION_CATALOG}
