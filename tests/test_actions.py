from __future__ import annotations

import io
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


def test_windows_volume_uses_direct_core_audio_without_zeroing(
    runner: ActionRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    runner.system = "windows"
    calls: list[tuple[str, float | bool]] = []
    monkeypatch.setattr(
        actions_module.windows_audio,
        "set_master_volume",
        lambda value: calls.append(("set", value)),
    )
    monkeypatch.setattr(
        actions_module.windows_audio,
        "change_master_volume",
        lambda value: calls.append(("change", value)),
    )
    monkeypatch.setattr(
        actions_module.windows_audio,
        "set_master_mute",
        lambda value: calls.append(("mute", value)),
    )

    runner._volume_set(37)
    runner._volume_delta(5)
    runner._set_muted(False)

    assert calls == [("set", 37), ("change", 5), ("mute", False)]
    assert runner.input.events == []


def test_windows_volume_query_uses_the_same_core_audio_state(
    runner: ActionRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    runner.system = "windows"
    monkeypatch.setattr(
        actions_module.windows_audio,
        "get_master_state",
        lambda: {"volume": 64, "muted": False},
    )

    assert runner._query_volume() == {"volume": 64, "muted": False}


def test_recording_stop_uses_the_preset_that_started_recording(
    runner: ActionRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[tuple[str, str, dict[str, object]]] = []
    start_preset = ActionPreset(
        id="record-start",
        name="record",
        action_type="recording.toggle",
        config={"start_command": "start-recorder", "stop_command": "stop-recorder"},
    )
    other_preset = ActionPreset(
        id="record-other",
        name="other",
        action_type="recording.toggle",
        config={"start_command": "other-start", "stop_command": "other-stop"},
    )
    monkeypatch.setattr(
        runner,
        "_start_recording",
        lambda preset, variables: calls.append(("start", preset.id, dict(variables))),
    )
    monkeypatch.setattr(
        runner,
        "_stop_recording",
        lambda preset, variables: calls.append(("stop", preset.id, dict(variables))),
    )

    started = runner._handle_recording_toggle(start_preset, "start", None, {"source": "first"})
    stopped = runner._handle_recording_toggle(other_preset, "stop", None, {"source": "second"})

    assert started.state["recording"] is True
    assert started.state["recording_started_at"]
    assert started.state["recording_elapsed_ms"] >= 0
    assert stopped.state == {
        "recording": False,
        "recording_started_at": None,
        "recording_elapsed_ms": 0,
    }
    assert calls == [
        ("start", "record-start", {"source": "first"}),
        ("stop", "record-start", {"source": "first"}),
    ]


def test_finished_recording_process_clears_all_recording_state(runner: ActionRunner) -> None:
    preset = ActionPreset(name="record", action_type="recording.toggle")
    runner._recording_process = SimpleNamespace(poll=lambda: 0)
    runner._recording_process_authoritative = True
    runner._recording_assumed = True
    runner._recording_preset = preset
    runner._recording_variables = {"source": "test"}
    runner._state["recording"] = True

    snapshot = runner.state_snapshot()

    assert snapshot["recording"] is False
    assert snapshot["recording_started_at"] is None
    assert snapshot["recording_elapsed_ms"] == 0
    assert runner._recording_preset is None
    assert runner._recording_variables == {}
    assert runner._recording_process_authoritative is False
    assert runner._state["recording"] is False


def test_recording_snapshot_uses_pc_monotonic_elapsed_time(runner: ActionRunner) -> None:
    runner._recording_assumed = True
    runner._recording_started_at = "2026-08-01T00:00:00+00:00"
    runner._recording_started_monotonic = actions_module.time.monotonic() - 2.5

    snapshot = runner.state_snapshot()

    assert snapshot["recording"] is True
    assert snapshot["recording_started_at"] == "2026-08-01T00:00:00+00:00"
    assert 2400 <= snapshot["recording_elapsed_ms"] <= 2700


def test_simplescreenrecorder_uses_documented_save_commands(
    runner: ActionRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    class FakeProcess:
        def __init__(self) -> None:
            self.stdin = io.StringIO()
            self.wait_timeouts: list[float] = []
            self.signals: list[int] = []

        def poll(self) -> None:
            return None

        def wait(self, *, timeout: float) -> int:
            self.wait_timeouts.append(timeout)
            return 0

        def send_signal(self, value: int) -> None:
            self.signals.append(value)

    process = FakeProcess()
    popen_calls: list[tuple[list[str], dict[str, object]]] = []
    monkeypatch.setattr(
        actions_module.shutil,
        "which",
        lambda name: "/usr/bin/simplescreenrecorder"
        if name == "simplescreenrecorder"
        else None,
    )
    monkeypatch.setattr(
        actions_module.subprocess,
        "Popen",
        lambda command, **kwargs: (popen_calls.append((command, kwargs)) or process),
    )
    runner.system = "linux"
    preset = ActionPreset(name="record", action_type="recording.toggle")

    runner._start_recording(preset, {})
    runner._stop_recording(preset, {})

    assert popen_calls == [
        (
            ["simplescreenrecorder", "--start-hidden", "--start-recording"],
            {
                "stdin": actions_module.subprocess.PIPE,
                "text": True,
                "start_new_session": True,
            },
        )
    ]
    assert process.stdin.getvalue() == "record-save\nquit\n"
    assert process.wait_timeouts == [runner._RECORDING_FINALIZE_TIMEOUT_SECONDS]
    assert process.signals == []


def test_recording_finalize_timeout_never_terminates_process(
    runner: ActionRunner,
) -> None:
    class SlowProcess:
        def __init__(self) -> None:
            self.stdin = io.StringIO()
            self.terminated = False

        def poll(self) -> None:
            return None

        def wait(self, *, timeout: float) -> int:
            raise actions_module.subprocess.TimeoutExpired("simplescreenrecorder", timeout)

        def terminate(self) -> None:
            self.terminated = True

    process = SlowProcess()
    runner._recording_process = process  # type: ignore[assignment]
    runner._recording_stdin_control = True

    with pytest.raises(RuntimeError, match="強制終了していません"):
        runner._stop_recording(
            ActionPreset(name="record", action_type="recording.toggle"), {}
        )

    assert process.stdin.getvalue() == "record-save\nquit\n"
    assert process.terminated is False
    assert runner._recording_process is process


def test_gamebar_frame_count_uses_recorded_h264_access_units(
    runner: ActionRunner, tmp_path: Path
) -> None:
    capture = tmp_path / "capture.mp4"
    capture.write_bytes(
        b"header"
        + b"\x00\x00\x00\x02\x09\x10"
        + b"payload"
        + b"\x00\x00\x00\x02\x09\x30" * 89
    )

    assert runner._gamebar_h264_frame_count(capture) == 90


@pytest.mark.asyncio
async def test_screenshot_defaults_to_project_share_and_allows_custom_directory(
    runner: ActionRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project_dir = tmp_path / "Praxis"
    runner.transfer_base_dir = project_dir
    saved: list[Path] = []
    monkeypatch.setattr(runner, "_take_screenshot", lambda path: saved.append(path))

    default_result = await runner.execute(
        ActionPreset(name="capture", action_type="screenshot.take")
    )
    custom_result = await runner.execute(
        ActionPreset(
            name="custom capture",
            action_type="screenshot.take",
            config={"save_directory": "captures"},
        )
    )

    assert default_result.status == "ok"
    assert custom_result.status == "ok"
    assert saved[0].parent == project_dir / "share"
    assert saved[1].parent == project_dir / "captures"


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


@pytest.mark.asyncio
async def test_active_text_capture_preserves_clipboard_and_collapses_selection(
    runner: ActionRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    clipboard = {"text": "original clipboard"}
    hotkeys: list[tuple[str, ...]] = []
    runner.capabilities["clipboard"] = {"supported": True}

    monkeypatch.setattr(runner, "get_pc_clipboard", lambda: clipboard["text"])
    monkeypatch.setattr(
        runner,
        "set_pc_clipboard",
        lambda text: clipboard.__setitem__("text", text),
    )

    def hotkey(*keys: str) -> None:
        hotkeys.append(keys)
        if keys[-1] == "c":
            clipboard["text"] = "focused field"

    monkeypatch.setattr(runner.input, "hotkey", hotkey)

    assert await runner.capture_active_text() == "focused field"
    assert clipboard["text"] == "original clipboard"
    assert hotkeys == [("ctrl", "a"), ("ctrl", "c"), ("right",)]


@pytest.mark.asyncio
async def test_active_text_capture_stops_when_focus_changes(
    runner: ActionRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    clipboard = {"text": "original clipboard"}
    hotkeys: list[tuple[str, ...]] = []
    runner.capabilities["clipboard"] = {"supported": True}
    monkeypatch.setattr(runner, "get_pc_clipboard", lambda: clipboard["text"])
    monkeypatch.setattr(
        runner,
        "set_pc_clipboard",
        lambda text: clipboard.__setitem__("text", text),
    )

    def hotkey(*keys: str) -> None:
        hotkeys.append(keys)
        runner.cancel_active_text_edit()

    monkeypatch.setattr(runner.input, "hotkey", hotkey)

    with pytest.raises(RuntimeError, match="入力先が変わった"):
        await runner.capture_active_text()

    assert hotkeys == [("ctrl", "a")]
    assert clipboard["text"] == "original clipboard"


@pytest.mark.asyncio
async def test_active_text_edit_pastes_unicode_and_preserves_clipboard(
    runner: ActionRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    clipboard = {"text": "original clipboard"}
    runner.capabilities["clipboard"] = {"supported": True}
    monkeypatch.setattr(runner, "get_pc_clipboard", lambda: clipboard["text"])
    monkeypatch.setattr(
        runner,
        "set_pc_clipboard",
        lambda text: clipboard.__setitem__("text", text),
    )
    monkeypatch.setattr(actions_module.time, "sleep", lambda _seconds: None)

    await runner.edit_active_text(4, "ああ\n変換")

    assert runner.input.events == [
        ("edit_text", 4, ""),
        ("hotkey", "ctrl", "v"),
        ("hotkey", "enter"),
        ("hotkey", "ctrl", "v"),
    ]
    assert clipboard["text"] == "original clipboard"


@pytest.mark.asyncio
async def test_active_text_edit_stops_before_paste_when_focus_changes(
    runner: ActionRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    clipboard = {"text": "original clipboard"}
    hotkeys: list[tuple[str, ...]] = []
    runner.capabilities["clipboard"] = {"supported": True}
    monkeypatch.setattr(runner, "get_pc_clipboard", lambda: clipboard["text"])
    monkeypatch.setattr(
        runner,
        "set_pc_clipboard",
        lambda text: clipboard.__setitem__("text", text),
    )
    monkeypatch.setattr(
        runner.input,
        "edit_text",
        lambda _delete, _text: runner.cancel_active_text_edit(),
    )
    monkeypatch.setattr(runner.input, "hotkey", lambda *keys: hotkeys.append(keys))

    with pytest.raises(RuntimeError, match="入力先が変わった"):
        await runner.edit_active_text(1, "貼り付けない")

    assert hotkeys == []
    assert clipboard["text"] == "original clipboard"
