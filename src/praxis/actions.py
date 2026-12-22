from __future__ import annotations

import asyncio
import ctypes
import os
import platform
import shlex
import shutil
import signal
import subprocess
import time
import webbrowser
from datetime import datetime, timedelta, timezone
from pathlib import Path
from string import Formatter
from typing import Any

import pyperclip

from . import windows_audio
from .applications import launch_application
from .catalog import CATALOG_BY_TYPE
from .clipboard import TkClipboard
from .config_store import ConfigStore
from .input_backend import InputBackend
from .local_assets import resolve_script
from .models import ActionPreset, ActionResult
from .platform_paths import open_path
from .security import command_looks_privileged


class SafeFormatDict(dict[str, Any]):
    def __missing__(self, key: str) -> str:
        return "{" + key + "}"


def _render(value: str, variables: dict[str, Any]) -> str:
    # Reject attribute/index traversal in placeholders. Only flat names are allowed.
    for _, field_name, _, _ in Formatter().parse(value):
        if field_name and any(char in field_name for char in ".[]"):
            raise ValueError(f"Unsupported placeholder: {field_name}")
    return value.format_map(SafeFormatDict(variables))


def _shell_join(parts: list[str]) -> str:
    if os.name == "nt":
        return subprocess.list2cmdline(parts)
    return shlex.join(parts)


def _linux_terminal_launcher(command: list[str], *, keep_open: bool) -> list[str]:
    command_line = _shell_join(command)
    if keep_open:
        command_line = (
            f"{command_line}; status=$?; "
            'printf "\\nPraxis exit code %s\\n" "$status"; exec bash -i'
        )
    else:
        command_line = f"exec {command_line}"
    shell = ["bash", "-lc", command_line]
    if terminal := shutil.which("gnome-terminal"):
        return [terminal, "--", *shell]
    if terminal := shutil.which("kgx"):
        return [terminal, "--", *shell]
    if terminal := shutil.which("konsole"):
        return [terminal, "-e", *shell]
    if terminal := shutil.which("terminator"):
        return [terminal, "-x", *shell]
    if terminal := shutil.which("x-terminal-emulator"):
        return [terminal, "-e", *shell]
    raise RuntimeError("Linux terminal unavailable.")


def _windows_terminal_launcher(
    command: list[str], *, keep_open: bool, shell: bool
) -> list[str]:
    if not keep_open and not shell:
        return command
    command_processor = os.environ.get("COMSPEC", "cmd.exe")
    mode = "/k" if keep_open else "/c"
    return [command_processor, "/d", mode, subprocess.list2cmdline(command)]


class ActionRunner:
    # Game Bar exposes encoded H.264 frames about half a second after capture.
    # This is encoder pipeline depth, separate from the variable hotkey/start delay.
    _GAMEBAR_ENCODER_PIPELINE_SECONDS = 0.55
    _RECORDING_FINALIZE_TIMEOUT_SECONDS = 30.0

    def __init__(
        self,
        store: ConfigStore,
        input_backend: InputBackend,
        capabilities: dict[str, dict[str, Any]],
        *,
        transfer_base_dir: Path | None = None,
    ) -> None:
        self.store = store
        self.input = input_backend
        self.capabilities = capabilities
        self.transfer_base_dir = Path(transfer_base_dir or store.data_dir)
        self.system = platform.system().lower()
        self._recording_process: subprocess.Popen[str] | None = None
        self._recording_process_authoritative = False
        self._recording_stdin_control = False
        self._recording_assumed = False
        self._recording_preset: ActionPreset | None = None
        self._recording_variables: dict[str, Any] = {}
        self._recording_started_at: str | None = None
        self._recording_started_monotonic: float | None = None
        self._recording_capture_path: Path | None = None
        self._recording_observed = False
        self._state: dict[str, Any] = {}
        self._action_lock = asyncio.Lock()
        self._tk_clipboard: TkClipboard | None = None
        self._active_text_edit_generation = 0

    def preset_support(self, preset: ActionPreset) -> dict[str, Any]:
        entry = CATALOG_BY_TYPE.get(preset.action_type)
        if entry is None:
            return {"supported": False, "reason": "Unknown action.", "quality": "unknown"}
        capability = self.capabilities.get(entry["capability"], {"supported": False, "reason": "Compatibility unknown."})
        if preset.action_type == "recording.toggle" and preset.config.get("start_command"):
            return {"supported": True, "reason": "Using custom recording commands.", "quality": "configured"}
        return capability

    async def execute(
        self,
        preset: ActionPreset,
        *,
        request_id: str | None = None,
        value: float | None = None,
        variables: dict[str, Any] | None = None,
    ) -> ActionResult:
        variables = dict(variables or {})
        if value is not None:
            variables["value"] = value

        if not preset.enabled:
            return ActionResult(request_id=request_id, status="unsupported", message="Action disabled on PC.")

        support = self.preset_support(preset)
        if not support.get("supported"):
            return ActionResult(
                request_id=request_id,
                status="unsupported",
                message=support.get("reason") or "Unavailable on this PC.",
            )

        handler = getattr(self, f"_handle_{preset.action_type.replace('.', '_')}", None)
        if handler is None:
            return ActionResult(request_id=request_id, status="unsupported", message="Action unavailable.")

        async with self._action_lock:
            try:
                return await asyncio.to_thread(handler, preset, request_id, value, variables)
            except Exception as exc:
                return ActionResult(
                    request_id=request_id,
                    status="error",
                    message=f"Action failed: {exc}",
                    state_quality="observed",
                )

    def _result(
        self,
        message: str,
        request_id: str | None,
        *,
        state: dict[str, Any] | None = None,
        quality: str = "observed",
    ) -> ActionResult:
        return ActionResult(
            request_id=request_id,
            status="ok",
            message=message,
            state=state or {},
            state_quality=quality,  # type: ignore[arg-type]
        )

    def _question(self, message: str, request_id: str | None, field: str) -> ActionResult:
        return ActionResult(
            request_id=request_id,
            status="question",
            message=message,
            question={"kind": "pc_configuration", "field": field, "action": "open_admin"},
            state_quality="observed",
        )

    def _handle_app_launch(self, preset: ActionPreset, request_id: str | None, _value: float | None, variables: dict[str, Any]) -> ActionResult:
        application_id = str(preset.config.get("application_id", "")).strip()
        if application_id:
            launch_application(application_id)
            return self._result(f"{preset.name} launched.", request_id)
        command = str(preset.config.get("command", "")).strip()
        if not command:
            return self._question("Select an app in PC settings.", request_id, "command")
        arguments = [str(item) for item in preset.config.get("arguments", [])]
        rendered = [_render(item, variables) for item in arguments]
        if command_looks_privileged(command, rendered) and not self._privileged_allowed(preset):
            raise PermissionError("Administrator privileges are not allowed.")
        subprocess.Popen([_render(command, variables), *rendered], start_new_session=True)
        return self._result(f"{preset.name} launched.", request_id)

    def _handle_app_rotate(self, preset: ActionPreset, request_id: str | None, _value: float | None, _variables: dict[str, Any]) -> ActionResult:
        direction = preset.config.get("direction", "next")
        if self.system == "darwin":
            keys = ("cmd", "shift", "tab") if direction == "previous" else ("cmd", "tab")
        else:
            keys = ("alt", "shift", "tab") if direction == "previous" else ("alt", "tab")
        self.input.hotkey(*keys)
        return self._result("Switched app.", request_id, quality="best_effort")

    def _handle_url_open(self, preset: ActionPreset, request_id: str | None, _value: float | None, variables: dict[str, Any]) -> ActionResult:
        url = str(preset.config.get("url", "")).strip()
        if not url:
            return self._question("Set a URL on your PC.", request_id, "url")
        if not url.lower().startswith(("http://", "https://")):
            raise ValueError("Use an HTTP or HTTPS URL.")
        webbrowser.open(_render(url, variables), new=2)
        return self._result("Page opened.", request_id)

    def _handle_path_open(self, preset: ActionPreset, request_id: str | None, _value: float | None, variables: dict[str, Any]) -> ActionResult:
        raw_path = str(preset.config.get("path", "")).strip()
        if not raw_path:
            return self._question("Set a file or folder path.", request_id, "path")
        path = Path(_render(os.path.expandvars(os.path.expanduser(raw_path)), variables))
        if not path.exists():
            raise FileNotFoundError(path)
        open_path(path, system=self.system)
        return self._result(f"{path.name or path} opened.", request_id)

    def _handle_text_type(self, preset: ActionPreset, request_id: str | None, _value: float | None, variables: dict[str, Any]) -> ActionResult:
        text = str(preset.config.get("text", ""))
        if not text:
            return self._question("Set the text first.", request_id, "text")
        interval = max(0.0, min(float(preset.config.get("interval", 0.0)), 1.0))
        self.input.type_text(_render(text, variables), interval)
        return self._result("Text entered.", request_id)

    def _handle_screenshot_take(self, preset: ActionPreset, request_id: str | None, _value: float | None, _variables: dict[str, Any]) -> ActionResult:
        directory = self._output_dir(str(preset.config.get("save_directory", "share")))
        prefix = self._safe_filename(str(preset.config.get("filename_prefix", "screenshot")))
        path = directory / f"{prefix}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.png"
        self._take_screenshot(path)
        return self._result(
            f"Screenshot saved: {path.name}",
            request_id,
            state={"file": path.name},
        )

    def _handle_recording_toggle(self, preset: ActionPreset, request_id: str | None, _value: float | None, variables: dict[str, Any]) -> ActionResult:
        if (
            self._recording_process_authoritative
            and self._recording_process
            and self._recording_process.poll() is not None
        ):
            self._recording_process = None
            self._recording_process_authoritative = False
            self._recording_stdin_control = False
            self._recording_assumed = False
            self._recording_preset = None
            self._recording_variables = {}
            self._clear_recording_timing()
            self._state.update(self._recording_state(False))

        if self._recording_assumed:
            active_preset = self._recording_preset or preset
            active_variables = (
                dict(self._recording_variables) if self._recording_preset else variables
            )
            was_authoritative = self._recording_process_authoritative or self._recording_observed
            self._stop_recording(active_preset, active_variables)
            self._recording_assumed = False
            self._recording_preset = None
            self._recording_variables = {}
            self._clear_recording_timing()
            stopped_state = self._recording_state(False)
            self._state.update(stopped_state)
            return self._result(
                "Recording stopped.",
                request_id,
                state=stopped_state,
                quality="observed" if was_authoritative else "best_effort",
            )

        self._start_recording(preset, variables)
        if self._recording_started_monotonic is None:
            self._mark_recording_started()
        self._recording_assumed = True
        self._recording_preset = preset.model_copy(deep=True)
        self._recording_variables = dict(variables)
        started_state = self._recording_state(True)
        self._state.update(started_state)
        return self._result(
            "Recording started.",
            request_id,
            state=started_state,
            quality="observed" if self._recording_process_authoritative or self._recording_observed else "best_effort",
        )

    def _handle_audio_volume_delta(self, preset: ActionPreset, request_id: str | None, _value: float | None, _variables: dict[str, Any]) -> ActionResult:
        delta = max(-100.0, min(100.0, float(preset.config.get("delta", 0))))
        self._volume_delta(delta)
        state = self._query_volume()
        return self._result(
            f"Volume {delta:+g}%",
            request_id,
            state=state,
            quality="observed" if state else "best_effort",
        )

    def _handle_audio_volume_set(self, _preset: ActionPreset, request_id: str | None, value: float | None, _variables: dict[str, Any]) -> ActionResult:
        if value is None:
            raise ValueError("Missing volume level.")
        value = max(0.0, min(100.0, value))
        self._volume_set(value)
        observed_state = self._query_volume()
        state = observed_state or {"volume": round(value)}
        return self._result(
            f"Volume {round(value)}%",
            request_id,
            state=state,
            quality="observed" if observed_state else "assumed",
        )

    def _handle_audio_mute_toggle(self, _preset: ActionPreset, request_id: str | None, _value: float | None, _variables: dict[str, Any]) -> ActionResult:
        self._mute_toggle()
        state = self._query_volume()
        return self._result(
            "Mute toggled.",
            request_id,
            state=state,
            quality="observed" if state and "muted" in state else "best_effort",
        )

    def _handle_media_play_pause(self, _preset: ActionPreset, request_id: str | None, _value: float | None, _variables: dict[str, Any]) -> ActionResult:
        if self.system == "linux" and shutil.which("playerctl"):
            subprocess.run(["playerctl", "play-pause"], check=True)
        else:
            self.input.hotkey("media_play_pause")
        return self._result("Playback toggled.", request_id, quality="best_effort")

    def _handle_window_command(self, preset: ActionPreset, request_id: str | None, _value: float | None, _variables: dict[str, Any]) -> ActionResult:
        command = str(preset.config.get("command", ""))
        if command not in {"maximize", "minimize", "left", "right"}:
            return self._question("Select a window action.", request_id, "command")
        self._window_command(command)
        return self._result(f"Window action {command} complete.", request_id, quality="best_effort")

    def _handle_desktop_switch(self, preset: ActionPreset, request_id: str | None, _value: float | None, _variables: dict[str, Any]) -> ActionResult:
        direction = preset.config.get("direction", "next")
        arrow = "right" if direction == "next" else "left"
        if self.system == "windows":
            self.input.hotkey("ctrl", "win", arrow)
        elif self.system == "darwin":
            self.input.hotkey("ctrl", arrow)
        elif shutil.which("xdotool"):
            count = int(subprocess.check_output(["xdotool", "get_num_desktops"], text=True).strip())
            current = int(subprocess.check_output(["xdotool", "get_desktop"], text=True).strip())
            if count < 1:
                raise RuntimeError("Desktop not found.")
            offset = 1 if direction == "next" else -1
            target = (current + offset) % count
            subprocess.run(["xdotool", "set_desktop", str(target)], check=True)
        else:
            self.input.hotkey("ctrl", "alt", arrow)
        return self._result("Switched desktop.", request_id, quality="best_effort")

    def _handle_pc_lock(self, _preset: ActionPreset, request_id: str | None, _value: float | None, _variables: dict[str, Any]) -> ActionResult:
        if self.system == "windows":
            if not ctypes.windll.user32.LockWorkStation():
                raise OSError("LockWorkStation failed")
        elif self.system == "darwin":
            self.input.hotkey("ctrl", "cmd", "q")
        else:
            commands = [
                ["loginctl", "lock-session"],
                ["xdg-screensaver", "lock"],
                ["gnome-screensaver-command", "-l"],
            ]
            for command in commands:
                if shutil.which(command[0]):
                    subprocess.run(command, check=True)
                    break
            else:
                raise RuntimeError("No lock command available.")
        return self._result("PC locked.", request_id)

    def _handle_script_run(self, preset: ActionPreset, request_id: str | None, _value: float | None, variables: dict[str, Any]) -> ActionResult:
        script_reference = str(preset.config.get("script_file", "")).strip()
        local_script = resolve_script(script_reference) if script_reference else None
        command = str(preset.config.get("command", "")).strip()
        if script_reference and local_script is None:
            raise FileNotFoundError("Script not found.")
        if local_script is None and not command:
            return self._question("Set a script command.", request_id, "command")
        arguments = preset.config.get("arguments", [])
        if isinstance(arguments, str):
            arguments = [line for line in arguments.splitlines() if line.strip()]
        rendered_command = _render(command, variables) if local_script is None else "/bin/bash"
        rendered_arguments = [_render(str(item), variables) for item in arguments]
        if local_script is not None:
            rendered_arguments.insert(0, str(local_script))
        if command_looks_privileged(rendered_command, rendered_arguments) and not self._privileged_allowed(preset):
            raise PermissionError("Administrator privileges require explicit approval on the PC.")

        shell = bool(preset.config.get("shell", False))
        wait = bool(preset.config.get("wait", False))
        run_in_terminal = bool(preset.config.get("run_in_terminal", False))
        cwd_raw = str(preset.config.get("working_directory", "")).strip()
        cwd = Path(os.path.expandvars(os.path.expanduser(cwd_raw))) if cwd_raw else None
        if cwd and not cwd.is_dir():
            raise NotADirectoryError(cwd)

        if run_in_terminal:
            keep_terminal_open = bool(preset.config.get("keep_terminal_open", False))
            if self.system == "linux":
                command_parts = [rendered_command, *rendered_arguments]
                if shell:
                    command_parts = ["bash", "-lc", _shell_join(command_parts)]
                terminal_command = _linux_terminal_launcher(
                    command_parts,
                    keep_open=keep_terminal_open,
                )
                process = subprocess.Popen(
                    terminal_command,
                    cwd=cwd,
                    text=True,
                    start_new_session=True,
                )
            elif self.system == "windows":
                terminal_command = _windows_terminal_launcher(
                    [rendered_command, *rendered_arguments],
                    keep_open=keep_terminal_open,
                    shell=shell,
                )
                process = subprocess.Popen(
                    terminal_command,
                    cwd=cwd,
                    text=True,
                    creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0),
                )
            else:
                raise RuntimeError("Terminal unavailable on this system.")
            return self._result("Script started in terminal.", request_id, state={"pid": process.pid})
        if shell:
            command_line = _shell_join([rendered_command, *rendered_arguments])
            process = subprocess.Popen(command_line, cwd=cwd, shell=True, text=True, start_new_session=True)
        else:
            process = subprocess.Popen([rendered_command, *rendered_arguments], cwd=cwd, text=True, start_new_session=True)
        if wait:
            return_code = process.wait(timeout=float(preset.config.get("timeout_seconds", 60)))
            if return_code != 0:
                raise RuntimeError(f"Exit code {return_code}")
            return self._result("Script finished.", request_id, state={"return_code": return_code})
        return self._result("Script started.", request_id, state={"pid": process.pid})

    def get_pc_clipboard(self) -> str:
        self._ensure_clipboard()
        if self.capabilities["clipboard"].get("backend") == "tkinter":
            return self._tk_clipboard_backend().get_text()
        value = pyperclip.paste()
        return value if isinstance(value, str) else str(value)

    def set_pc_clipboard(self, text: str) -> None:
        self._ensure_clipboard()
        if self.capabilities["clipboard"].get("backend") == "tkinter":
            self._tk_clipboard_backend().set_text(text)
            return
        pyperclip.copy(text)

    async def copy_selection(self) -> None:
        """Send Copy to the foreground app without reading or restoring the clipboard."""
        modifier = "cmd" if self.system == "darwin" else "ctrl"
        async with self._action_lock:
            await asyncio.to_thread(self.input.hotkey, modifier, "c")

    async def capture_active_text(self) -> str:
        """Copy the focused desktop text control while preserving the clipboard."""
        async with self._action_lock:
            generation = self._active_text_edit_generation
            return await asyncio.to_thread(self._capture_active_text, generation)

    async def edit_active_text(self, delete_before: int, text: str) -> None:
        """Edit the focused control without reinterpreting Unicode as key positions."""
        async with self._action_lock:
            generation = self._active_text_edit_generation
            await asyncio.to_thread(
                self._edit_active_text,
                delete_before,
                text,
                generation,
            )

    async def replace_active_text(self, text: str) -> None:
        """Replace the focused control with an already validated next value."""
        async with self._action_lock:
            generation = self._active_text_edit_generation
            await asyncio.to_thread(self._replace_active_text, text, generation)

    def cancel_active_text_edit(self) -> None:
        """Prevent an in-flight edit from continuing after the focus target changed."""
        self._active_text_edit_generation += 1

    def _ensure_active_text_edit(self, generation: int) -> None:
        if generation != self._active_text_edit_generation:
            raise RuntimeError("Text field changed. Typing stopped.")

    def _edit_active_text(self, delete_before: int, text: str, generation: int) -> None:
        self._ensure_clipboard()
        original = self.get_pc_clipboard()

        # Backspace is layout-independent. Ordinary text is pasted so Japanese
        # and other Unicode input is not remapped by the desktop keyboard layout.
        self._ensure_active_text_edit(generation)
        self.input.edit_text(max(0, delete_before), "")
        if not text:
            return

        normalized = text.replace("\r\n", "\n").replace("\r", "\n")
        # Paste the complete committed edit, including newlines and tabs.
        # Turning control characters into synthetic keys is unreliable on
        # some X11/desktop combinations and can trigger form actions rather
        # than reproduce the text represented by the mobile editor.
        self._paste_active_text(normalized, generation, original, select_all=False)

    def _replace_active_text(self, text: str, generation: int) -> None:
        self._ensure_clipboard()
        original = self.get_pc_clipboard()
        normalized = text.replace("\r\n", "\n").replace("\r", "\n")
        self._paste_active_text(normalized, generation, original, select_all=True)

    def _paste_active_text(
        self,
        text: str,
        generation: int,
        original_clipboard: str,
        *,
        select_all: bool,
    ) -> None:
        modifier = "cmd" if self.system == "darwin" else "ctrl"
        try:
            self._ensure_active_text_edit(generation)
            self.set_pc_clipboard(text)
            if select_all:
                self._ensure_active_text_edit(generation)
                self.input.hotkey(modifier, "a")
            self._ensure_active_text_edit(generation)
            self.input.hotkey(modifier, "v")
            # Some desktop toolkits request clipboard contents just after the
            # key event instead of synchronously inside it.
            time.sleep(0.05)
        finally:
            self._restore_pc_clipboard(original_clipboard)

    def _capture_active_text(self, generation: int) -> str:
        self._ensure_clipboard()
        original = self.get_pc_clipboard()
        sentinel = f"__PRAXIS_ACTIVE_TEXT_{time.monotonic_ns()}__"
        modifier = "cmd" if self.system == "darwin" else "ctrl"
        selected = False
        try:
            self._ensure_active_text_edit(generation)
            self.set_pc_clipboard(sentinel)
            self._ensure_active_text_edit(generation)
            self.input.hotkey(modifier, "a")
            selected = True
            self._ensure_active_text_edit(generation)
            self.input.hotkey(modifier, "c")
            deadline = time.monotonic() + 0.35
            while time.monotonic() < deadline:
                self._ensure_active_text_edit(generation)
                try:
                    captured = self.get_pc_clipboard()
                except Exception:
                    captured = sentinel
                if captured != sentinel:
                    return captured
                time.sleep(0.015)
            # Copying an empty text control commonly leaves the clipboard
            # unchanged. Treat that as an empty field so new text can still be
            # entered; the user explicitly selected the target before syncing.
            return ""
        finally:
            if selected and generation == self._active_text_edit_generation:
                try:
                    self.input.hotkey("right")
                except Exception:
                    pass
            self._restore_pc_clipboard(original)

    def _restore_pc_clipboard(self, text: str) -> None:
        last_error: Exception | None = None
        for attempt in range(3):
            try:
                self.set_pc_clipboard(text)
                return
            except Exception as exc:
                last_error = exc
                if attempt < 2:
                    time.sleep(0.02)
        raise RuntimeError("Could not restore PC clipboard.") from last_error

    def _tk_clipboard_backend(self) -> TkClipboard:
        if self._tk_clipboard is None:
            self._tk_clipboard = TkClipboard()
        return self._tk_clipboard

    def _ensure_clipboard(self) -> None:
        capability = self.capabilities.get("clipboard", {})
        if not capability.get("supported"):
            raise RuntimeError(capability.get("reason") or "Clipboard unavailable on this PC.")

    def _mark_recording_started(self, *, elapsed_seconds: float = 0.0) -> None:
        elapsed = max(0.0, float(elapsed_seconds))
        self._recording_started_at = (
            datetime.now(timezone.utc) - timedelta(seconds=elapsed)
        ).isoformat()
        self._recording_started_monotonic = time.monotonic() - elapsed

    def _clear_recording_timing(self) -> None:
        self._recording_started_at = None
        self._recording_started_monotonic = None
        self._recording_capture_path = None
        self._recording_observed = False

    def _recording_state(self, recording: bool) -> dict[str, Any]:
        if not recording or self._recording_started_monotonic is None:
            return {
                "recording": False,
                "recording_started_at": None,
                "recording_elapsed_ms": 0,
            }
        elapsed_ms = max(0, round((time.monotonic() - self._recording_started_monotonic) * 1000))
        return {
            "recording": True,
            "recording_started_at": self._recording_started_at,
            "recording_elapsed_ms": elapsed_ms,
        }

    def state_snapshot(self) -> dict[str, Any]:
        snapshot = dict(self._state)
        volume = self._query_volume()
        if volume:
            snapshot.update(volume)
        if (
            self._recording_process_authoritative
            and self._recording_process
            and self._recording_process.poll() is not None
        ):
            self._recording_process = None
            self._recording_process_authoritative = False
            self._recording_stdin_control = False
            self._recording_assumed = False
            self._recording_preset = None
            self._recording_variables = {}
            self._clear_recording_timing()
            self._state.update(self._recording_state(False))
        snapshot.update(self._recording_state(self._recording_assumed))
        return snapshot

    def stop(self) -> None:
        try:
            self.input.release_all()
        finally:
            if self._recording_assumed and self._recording_preset:
                try:
                    self._stop_recording(self._recording_preset, self._recording_variables)
                except Exception:
                    # A recorder that is still finalizing must not be terminated:
                    # doing so can leave MP4 files without their moov index.
                    pass
            elif self._recording_process and self._recording_process.poll() is None:
                try:
                    self._finish_recording_process(self._recording_process)
                except Exception:
                    pass
            self._recording_process = None
            self._recording_process_authoritative = False
            self._recording_stdin_control = False
            self._recording_assumed = False
            self._recording_preset = None
            self._recording_variables = {}
            self._clear_recording_timing()
            if self._tk_clipboard is not None:
                self._tk_clipboard.stop()
                self._tk_clipboard = None

    def _privileged_allowed(self, preset: ActionPreset) -> bool:
        config = self.store.config
        return bool(config.server.allow_privileged_scripts and preset.privileged)

    def _transfer_dir(self) -> Path:
        return self._output_dir(self.store.config.server.transfer_directory)

    def _output_dir(self, configured_value: str) -> Path:
        configured = Path(os.path.expandvars(os.path.expanduser(configured_value.strip() or "share")))
        if not configured.is_absolute():
            configured = self.transfer_base_dir / configured
        configured.mkdir(parents=True, exist_ok=True)
        return configured

    @staticmethod
    def _safe_filename(value: str) -> str:
        cleaned = "".join(char for char in value if char.isalnum() or char in "-_").strip("._")
        return cleaned or "capture"

    def _take_screenshot(self, path: Path) -> None:
        try:
            from PIL import ImageGrab

            image = ImageGrab.grab(all_screens=True)
            image.save(path)
            return
        except Exception:
            pass
        if self.system == "darwin" and shutil.which("screencapture"):
            subprocess.run(["screencapture", "-x", str(path)], check=True)
            return
        if shutil.which("gnome-screenshot"):
            subprocess.run(["gnome-screenshot", "-f", str(path)], check=True)
            return
        if shutil.which("scrot"):
            subprocess.run(["scrot", str(path)], check=True)
            return
        if shutil.which("import"):
            subprocess.run(["import", "-window", "root", str(path)], check=True)
            return
        raise RuntimeError("Screen capture unavailable.")

    def _start_recording(self, preset: ActionPreset, variables: dict[str, Any]) -> None:
        self._recording_process = None
        self._recording_process_authoritative = False
        self._recording_stdin_control = False
        self._clear_recording_timing()
        start_command = str(preset.config.get("start_command", "")).strip()
        if start_command:
            args = preset.config.get("start_arguments", [])
            rendered_args = [_render(str(item), variables) for item in args]
            if command_looks_privileged(start_command, rendered_args) and not self._privileged_allowed(preset):
                raise PermissionError("Recording cannot request administrator privileges.")
            shell = bool(preset.config.get("shell", False))
            rendered_command = _render(start_command, variables)
            if shell:
                command_line = _shell_join([rendered_command, *rendered_args])
                self._recording_process = subprocess.Popen(command_line, shell=True, text=True, start_new_session=True)
            else:
                self._recording_process = subprocess.Popen([rendered_command, *rendered_args], text=True, start_new_session=True)
            self._recording_process_authoritative = not bool(str(preset.config.get("stop_command", "")).strip())
            self._mark_recording_started()
            return
        if self.system == "linux" and shutil.which("simplescreenrecorder"):
            self._recording_process = subprocess.Popen(
                ["simplescreenrecorder", "--start-hidden", "--start-recording"],
                stdin=subprocess.PIPE,
                text=True,
                start_new_session=True,
            )
            self._recording_process_authoritative = True
            self._recording_stdin_control = True
            self._mark_recording_started()
            return
        if self.system == "windows":
            before = self._windows_capture_snapshot()
            self.input.hotkey("win", "alt", "r")
            confirmation = self._wait_for_windows_capture_start(before)
            if confirmation is None:
                raise RuntimeError(
                    "Could not confirm recording started on Windows."
                )
            self._recording_capture_path, recorded_seconds = confirmation
            self._recording_observed = True
            self._mark_recording_started(elapsed_seconds=recorded_seconds)
            self._recording_process_authoritative = False
            return
        raise RuntimeError("Set the start command on your PC.")

    def _stop_recording(self, preset: ActionPreset, variables: dict[str, Any]) -> None:
        stop_command = str(preset.config.get("stop_command", "")).strip()
        if stop_command:
            args = preset.config.get("stop_arguments", [])
            rendered_args = [_render(str(item), variables) for item in args]
            rendered_command = _render(stop_command, variables)
            if command_looks_privileged(rendered_command, rendered_args) and not self._privileged_allowed(preset):
                raise PermissionError("Stopping recording cannot request administrator privileges.")
            shell = bool(preset.config.get("shell", False))
            if shell:
                subprocess.run(_shell_join([rendered_command, *rendered_args]), check=True, shell=True, text=True)
            else:
                subprocess.run([rendered_command, *rendered_args], check=True)
            self._recording_process = None
            self._recording_stdin_control = False
        elif self._recording_process and self._recording_process.poll() is None:
            self._finish_recording_process(self._recording_process)
            self._recording_process = None
            self._recording_stdin_control = False
        elif self.system == "windows":
            self.input.hotkey("win", "alt", "r")
            self._wait_for_windows_capture_stop(self._recording_capture_path)
        else:
            raise RuntimeError("Set the stop command on your PC.")
        self._recording_process_authoritative = False

    def _finish_recording_process(self, process: subprocess.Popen[str]) -> None:
        if self._recording_stdin_control:
            if process.stdin is None:
                raise RuntimeError("Could not control SimpleScreenRecorder.")
            try:
                # SimpleScreenRecorder documents these commands as its safe
                # non-interactive save-and-exit path. record-save finalizes the
                # container before quit closes the application.
                process.stdin.write("record-save\nquit\n")
                process.stdin.flush()
            except (BrokenPipeError, OSError, ValueError) as exc:
                if process.poll() is None:
                    raise RuntimeError(
                        "Could not send save request to SimpleScreenRecorder."
                    ) from exc
        else:
            process.send_signal(signal.SIGINT)
        try:
            process.wait(timeout=self._RECORDING_FINALIZE_TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError(
                "Recording save unconfirmed."
                "Recorder still running."
            ) from exc

    def _windows_capture_directory(self) -> Path:
        videos = Path.home() / "Videos"
        try:
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders",
            ) as key:
                value, _kind = winreg.QueryValueEx(key, "My Video")
            videos = Path(os.path.expandvars(str(value)))
        except (ImportError, OSError):
            pass
        return videos / "Captures"

    def _windows_capture_snapshot(self) -> dict[Path, tuple[int, int]]:
        directory = self._windows_capture_directory()
        if not directory.is_dir():
            return {}
        snapshot: dict[Path, tuple[int, int]] = {}
        for path in directory.glob("*.mp4"):
            try:
                stat = path.stat()
                snapshot[path] = (stat.st_size, stat.st_ctime_ns)
            except OSError:
                continue
        return snapshot

    @staticmethod
    def _gamebar_h264_frame_count(path: Path) -> int:
        try:
            data = path.read_bytes()
        except OSError:
            return 0
        return data.count(b"\x00\x00\x00\x02\x09\x10") + data.count(
            b"\x00\x00\x00\x02\x09\x30"
        )

    def _wait_for_windows_capture_start(
        self,
        before: dict[Path, tuple[int, int]],
        *,
        timeout_seconds: float = 12.0,
    ) -> tuple[Path, float] | None:
        wait_started = time.monotonic()
        deadline = wait_started + timeout_seconds
        candidate: Path | None = None
        last_scanned_path: Path | None = None
        last_scanned_size = -1
        previous_frame_count = 0
        start_delay_estimates: list[float] = []
        while time.monotonic() < deadline:
            snapshot = self._windows_capture_snapshot()
            changed = [
                path
                for path, details in snapshot.items()
                if path not in before or details != before[path]
            ]
            if changed:
                candidate = max(changed, key=lambda path: snapshot[path][1])
                if candidate != last_scanned_path:
                    last_scanned_path = candidate
                    last_scanned_size = -1
                current_size = snapshot[candidate][0]
                if current_size == last_scanned_size:
                    time.sleep(0.05)
                    continue
                last_scanned_size = current_size
                frame_count = self._gamebar_h264_frame_count(candidate)
                if frame_count > previous_frame_count:
                    # Game BarのH.264には1フレームごとにアクセス単位区切りが入る。
                    # 最初の書き込みは内部バッファの一部だけなので、フレーム数から
                    # 逆算した開始時刻が安定するまで待ってから確定する。
                    observed_after = time.monotonic() - wait_started
                    recorded_seconds = (
                        frame_count / 30.0 + self._GAMEBAR_ENCODER_PIPELINE_SECONDS
                    )
                    start_delay_estimates.append(observed_after - recorded_seconds)
                    previous_frame_count = frame_count
                    recent = start_delay_estimates[-4:]
                    if (
                        frame_count >= 30
                        and len(recent) == 4
                        and max(recent) - min(recent) <= 0.25
                    ):
                        return candidate, recorded_seconds
            time.sleep(0.05)
        if candidate is not None and previous_frame_count > 0:
            return (
                candidate,
                previous_frame_count / 30.0
                + self._GAMEBAR_ENCODER_PIPELINE_SECONDS,
            )
        if candidate is not None:
            # HEVC/HDRでは上のH.264マーカーがないが、増加中の新規ファイルは
            # 録画開始を直接確認できた状態として扱う。
            return candidate, 0.0
        return None

    @staticmethod
    def _wait_for_windows_capture_stop(
        path: Path | None,
        *,
        timeout_seconds: float = 5.0,
    ) -> bool:
        if path is None:
            return False
        deadline = time.monotonic() + timeout_seconds
        previous: tuple[int, int] | None = None
        stable_samples = 0
        while time.monotonic() < deadline:
            try:
                stat = path.stat()
                current = (stat.st_size, stat.st_mtime_ns)
            except OSError:
                current = None
            if current is not None and current == previous:
                stable_samples += 1
                if stable_samples >= 5:
                    return True
            else:
                previous = current
                stable_samples = 0
            time.sleep(0.1)
        return False

    def _volume_delta(self, delta: float) -> None:
        amount = max(1, round(abs(delta)))
        if self.system == "windows":
            windows_audio.change_master_volume(delta)
            return
        if self.system == "darwin":
            script = f"set volume output volume ((output volume of (get volume settings)) + ({delta}))"
            subprocess.run(["osascript", "-e", script], check=True)
            if delta > 0:
                self._set_muted(False)
            return
        if self.system == "linux":
            if shutil.which("wpctl"):
                suffix = "+" if delta >= 0 else "-"
                subprocess.run(["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", f"{amount}%{suffix}"], check=True)
                if delta > 0:
                    self._set_muted(False)
                return
            if shutil.which("pactl"):
                sign = "+" if delta >= 0 else "-"
                subprocess.run(["pactl", "set-sink-volume", "@DEFAULT_SINK@", f"{sign}{amount}%"], check=True)
                if delta > 0:
                    self._set_muted(False)
                return
            if shutil.which("amixer"):
                suffix = "+" if delta >= 0 else "-"
                subprocess.run(["amixer", "sset", "Master", f"{amount}%{suffix}"], check=True)
                if delta > 0:
                    self._set_muted(False)
                return
        key = "media_volume_up" if delta >= 0 else "media_volume_down"
        repeats = max(1, round(amount / 2))
        for _ in range(repeats):
            self.input.hotkey(key)

    def _volume_set(self, value: float) -> None:
        value = max(0, min(100, round(value)))
        if self.system == "windows":
            windows_audio.set_master_volume(value)
            return
        if self.system == "darwin":
            subprocess.run(["osascript", "-e", f"set volume output volume {value}"], check=True)
            if value > 0:
                self._set_muted(False)
            return
        if self.system == "linux":
            if shutil.which("wpctl"):
                subprocess.run(["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", f"{value}%"], check=True)
                if value > 0:
                    self._set_muted(False)
                return
            if shutil.which("pactl"):
                subprocess.run(["pactl", "set-sink-volume", "@DEFAULT_SINK@", f"{value}%"], check=True)
                if value > 0:
                    self._set_muted(False)
                return
            if shutil.which("amixer"):
                subprocess.run(["amixer", "sset", "Master", f"{value}%"], check=True)
                if value > 0:
                    self._set_muted(False)
                return
        # Portable fallback: drive to zero and then raise in roughly 2% steps.
        for _ in range(60):
            self.input.hotkey("media_volume_down")
        for _ in range(round(value / 2)):
            self.input.hotkey("media_volume_up")

    def _mute_toggle(self) -> None:
        if self.system == "windows":
            windows_audio.toggle_master_mute()
            return
        if self.system == "darwin":
            script = "set volume output muted not (output muted of (get volume settings))"
            subprocess.run(["osascript", "-e", script], check=True)
            return
        if self.system == "linux":
            if shutil.which("wpctl"):
                subprocess.run(["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "toggle"], check=True)
                return
            if shutil.which("pactl"):
                subprocess.run(["pactl", "set-sink-mute", "@DEFAULT_SINK@", "toggle"], check=True)
                return
            if shutil.which("amixer"):
                subprocess.run(["amixer", "sset", "Master", "toggle"], check=True)
                return
        self.input.hotkey("media_volume_mute")

    def _set_muted(self, muted: bool) -> None:
        if self.system == "windows":
            windows_audio.set_master_mute(muted)
            return
        enabled = "1" if muted else "0"
        if self.system == "darwin":
            value = "true" if muted else "false"
            subprocess.run(["osascript", "-e", f"set volume output muted {value}"], check=True)
            return
        if self.system == "linux":
            if shutil.which("wpctl"):
                subprocess.run(["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", enabled], check=True)
                return
            if shutil.which("pactl"):
                subprocess.run(["pactl", "set-sink-mute", "@DEFAULT_SINK@", enabled], check=True)
                return
            if shutil.which("amixer"):
                subprocess.run(["amixer", "sset", "Master", "mute" if muted else "unmute"], check=True)
                return
        observed = self._query_volume()
        if observed.get("muted") is not muted:
            self.input.hotkey("media_volume_mute")

    def _query_volume(self) -> dict[str, Any]:
        try:
            if self.system == "windows":
                return windows_audio.get_master_state()
            if self.system == "darwin" and shutil.which("osascript"):
                output = subprocess.check_output(
                    ["osascript", "-e", "get volume settings"], text=True, timeout=2
                )
                state: dict[str, Any] = {}
                for item in output.split(","):
                    key, _, raw = item.strip().partition(":")
                    if key == "output volume":
                        state["volume"] = int(raw.strip())
                    elif key == "output muted":
                        state["muted"] = raw.strip().lower() == "true"
                return state
            if self.system == "linux" and shutil.which("wpctl"):
                output = subprocess.check_output(
                    ["wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"], text=True, timeout=2
                ).strip()
                parts = output.split()
                state = {"volume": round(float(parts[1]) * 100)}
                state["muted"] = "[MUTED]" in output
                return state
            if self.system == "linux" and shutil.which("pactl"):
                volume_output = subprocess.check_output(
                    ["pactl", "get-sink-volume", "@DEFAULT_SINK@"], text=True, timeout=2
                )
                mute_output = subprocess.check_output(
                    ["pactl", "get-sink-mute", "@DEFAULT_SINK@"], text=True, timeout=2
                )
                percent = next(token for token in volume_output.split() if token.endswith("%"))
                return {"volume": int(percent.rstrip("%")), "muted": mute_output.strip().endswith("yes")}
        except Exception:
            return {}
        return {}

    def _window_command(self, command: str) -> None:
        if self.system == "windows":
            mapping = {
                "maximize": ("win", "up"),
                "minimize": ("win", "down"),
                "left": ("win", "left"),
                "right": ("win", "right"),
            }
            self.input.hotkey(*mapping[command])
            return
        if self.system == "darwin":
            scripts = {
                "maximize": 'tell application "System Events" to tell first application process whose frontmost is true to set value of attribute "AXFullScreen" of window 1 to true',
                "minimize": 'tell application "System Events" to tell first application process whose frontmost is true to set value of attribute "AXMinimized" of window 1 to true',
                "left": 'tell application "Finder" to set b to bounds of window of desktop\ntell application "System Events" to tell first application process whose frontmost is true to set position of window 1 to {0, 0}\ntell application "System Events" to tell first application process whose frontmost is true to set size of window 1 to {((item 3 of b) / 2) as integer, item 4 of b}',
                "right": 'tell application "Finder" to set b to bounds of window of desktop\ntell application "System Events" to tell first application process whose frontmost is true to set position of window 1 to {((item 3 of b) / 2) as integer, 0}\ntell application "System Events" to tell first application process whose frontmost is true to set size of window 1 to {((item 3 of b) / 2) as integer, item 4 of b}',
            }
            subprocess.run(["osascript", "-e", scripts[command]], check=True)
            return
        if command == "maximize" and shutil.which("wmctrl"):
            subprocess.run(["wmctrl", "-r", ":ACTIVE:", "-b", "add,maximized_vert,maximized_horz"], check=True)
            return
        if command == "minimize" and shutil.which("xdotool"):
            subprocess.run(["xdotool", "getactivewindow", "windowminimize"], check=True)
            return
        mapping = {
            "maximize": ("win", "up"),
            "minimize": ("win", "down"),
            "left": ("win", "left"),
            "right": ("win", "right"),
        }
        self.input.hotkey(*mapping[command])
