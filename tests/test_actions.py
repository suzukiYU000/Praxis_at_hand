from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

import praxis.actions as actions_module
from praxis.actions import ActionRunner
from praxis.capabilities import detect_capabilities
from praxis.config_store import ConfigStore
from praxis.input_backend import MockInputBackend
from praxis.models import ActionPreset


@pytest.fixture
def runner(tmp_path: Path) -> ActionRunner:
    store = ConfigStore(tmp_path / "data")
    return ActionRunner(store, MockInputBackend(), detect_capabilities(mock_input=True))


@pytest.mark.asyncio
async def test_missing_configuration_returns_question(runner: ActionRunner) -> None:
    result = await runner.execute(ActionPreset(name="URL", action_type="url.open"))
    assert result.status == "question"
    assert result.question["kind"] == "pc_configuration"


@pytest.mark.asyncio
async def test_privileged_script_is_blocked(runner: ActionRunner) -> None:
    preset = ActionPreset(
        name="blocked",
        action_type="script.run",
        config={"command": "sudo", "arguments": ["true"], "wait": True},
    )
    result = await runner.execute(preset)
    assert result.status == "error"
    assert "管理者権限" in result.message


@pytest.mark.asyncio
async def test_registered_safe_script_runs(runner: ActionRunner, tmp_path: Path) -> None:
    output = tmp_path / "script-result.txt"
    preset = ActionPreset(
        name="write",
        action_type="script.run",
        config={
            "command": sys.executable,
            "arguments": [
                "-c",
                "from pathlib import Path; import sys; Path(sys.argv[1]).write_text('ok', encoding='utf-8')",
                str(output),
            ],
            "wait": True,
            "timeout_seconds": 10,
        },
    )
    result = await runner.execute(preset)
    assert result.status == "ok"
    assert output.read_text(encoding="utf-8") == "ok"


@pytest.mark.asyncio
async def test_local_shell_file_opens_in_linux_terminal(
    runner: ActionRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    script_dir = tmp_path / "scripts"
    script_dir.mkdir()
    script = script_dir / "launch.sh"
    script.write_text("#!/bin/bash\ntrue\n", encoding="utf-8")
    monkeypatch.setenv("PRAXIS_ASSETS_DIR", str(tmp_path))
    runner.system = "linux"
    calls: list[tuple[list[str], dict]] = []
    monkeypatch.setattr(
        actions_module.shutil,
        "which",
        lambda name: "/usr/bin/gnome-terminal" if name == "gnome-terminal" else None,
    )
    monkeypatch.setattr(
        actions_module.subprocess,
        "Popen",
        lambda command, **kwargs: (
            calls.append((command, kwargs)) or SimpleNamespace(pid=321)
        ),
    )

    result = await runner.execute(
        ActionPreset(
            name="terminal script",
            action_type="script.run",
            config={
                "script_file": "local-script:launch.sh",
                "run_in_terminal": True,
            },
        )
    )

    assert result.status == "ok"
    assert calls[0][0][:5] == [
        "/usr/bin/gnome-terminal",
        "--",
        "bash",
        "-lc",
        f"exec /bin/bash {script}",
    ]


@pytest.mark.asyncio
async def test_stream_placeholders_are_flat_only(runner: ActionRunner) -> None:
    preset = ActionPreset(
        name="bad placeholder",
        action_type="script.run",
        config={"command": sys.executable, "arguments": ["{value.attr}"]},
    )
    result = await runner.execute(preset, value=1)
    assert result.status == "error"
    assert "Unsupported placeholder" in result.message


def test_setting_positive_volume_also_unmutes(
    runner: ActionRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    runner.system = "linux"
    calls: list[list[str]] = []
    monkeypatch.setattr(
        actions_module.shutil,
        "which",
        lambda name: "/usr/bin/pactl" if name == "pactl" else None,
    )
    monkeypatch.setattr(
        actions_module.subprocess,
        "run",
        lambda command, **_kwargs: calls.append(command),
    )

    runner._volume_set(25)

    assert calls == [
        ["pactl", "set-sink-volume", "@DEFAULT_SINK@", "25%"],
        ["pactl", "set-sink-mute", "@DEFAULT_SINK@", "0"],
    ]


@pytest.mark.asyncio
async def test_linux_desktop_rotation_wraps(runner: ActionRunner, monkeypatch: pytest.MonkeyPatch) -> None:
    runner.system = "linux"
    calls: list[list[str]] = []
    monkeypatch.setattr(actions_module.shutil, "which", lambda name: "/usr/bin/xdotool" if name == "xdotool" else None)
    monkeypatch.setattr(
        actions_module.subprocess,
        "check_output",
        lambda command, **_kwargs: "4\n" if command[-1] == "get_num_desktops" else "3\n",
    )
    monkeypatch.setattr(actions_module.subprocess, "run", lambda command, **_kwargs: calls.append(command))

    result = await runner.execute(
        ActionPreset(name="next desktop", action_type="desktop.switch", config={"direction": "next"})
    )

    assert result.status == "ok"
    assert calls == [["xdotool", "set_desktop", "0"]]


def test_setting_zero_volume_does_not_change_mute(
    runner: ActionRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    runner.system = "linux"
    calls: list[list[str]] = []
    monkeypatch.setattr(
        actions_module.shutil,
        "which",
        lambda name: "/usr/bin/pactl" if name == "pactl" else None,
    )
    monkeypatch.setattr(
        actions_module.subprocess,
        "run",
        lambda command, **_kwargs: calls.append(command),
    )

    runner._volume_set(0)

    assert calls == [["pactl", "set-sink-volume", "@DEFAULT_SINK@", "0%"]]


def test_tk_clipboard_backend_is_used(
    runner: ActionRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    class FakeTkClipboard:
        def __init__(self) -> None:
            self.text = "PC text"
            self.stopped = False

        def get_text(self) -> str:
            return self.text

        def set_text(self, text: str) -> None:
            self.text = text

        def stop(self) -> None:
            self.stopped = True

    monkeypatch.setattr(actions_module, "TkClipboard", FakeTkClipboard)
    runner.capabilities["clipboard"] = {"supported": True, "backend": "tkinter"}

    assert runner.get_pc_clipboard() == "PC text"
    runner.set_pc_clipboard("iPhone text")
    assert runner.get_pc_clipboard() == "iPhone text"
    backend = runner._tk_clipboard
    runner.stop()
    assert backend is not None
    assert backend.stopped is True
