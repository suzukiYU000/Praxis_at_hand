from __future__ import annotations

import os
import platform
import shutil
from dataclasses import asdict, dataclass
from typing import Any

import pyperclip

from .platform_paths import path_open_support


@dataclass(frozen=True)
class Capability:
    supported: bool
    reason: str = ""
    quality: str = "observed"

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _command_any(*names: str) -> str | None:
    for name in names:
        found = shutil.which(name)
        if found:
            return found
    return None


def _pynput_available() -> tuple[bool, str]:
    try:
        from pynput import keyboard, mouse  # noqa: F401

        return True, ""
    except Exception as exc:
        return False, f"Could not start pynput: {exc}"


def _tkinter_clipboard_available() -> bool:
    if not os.environ.get("DISPLAY"):
        return False
    root = None
    try:
        import tkinter as tk

        root = tk.Tk()
        root.withdraw()
        root.update_idletasks()
        return True
    except Exception:
        return False
    finally:
        if root is not None:
            try:
                root.destroy()
            except Exception:
                pass


def _clipboard_available() -> tuple[bool, str, str]:
    try:
        copy_function, paste_function = pyperclip.determine_clipboard()
        if getattr(copy_function, "__name__", "") and getattr(paste_function, "__name__", ""):
            return True, "", "pyperclip"
    except Exception:
        pass
    system = platform.system().lower()
    if system == "linux":
        if os.environ.get("WAYLAND_DISPLAY") or os.environ.get("XDG_SESSION_TYPE", "").lower() == "wayland":
            return False, "Install wl-clipboard and restart Praxis for Wayland clipboard support.", ""
        if _tkinter_clipboard_available():
            return True, "", "tkinter"
        return False, "Install xclip, xsel, Tk or wl-clipboard to use the clipboard.", ""
    return False, "No clipboard service available.", ""


def detect_capabilities(mock_input: bool = False) -> dict[str, dict[str, Any]]:
    system = platform.system().lower()
    session = os.environ.get("XDG_SESSION_TYPE", "").lower()
    wayland = bool(os.environ.get("WAYLAND_DISPLAY")) or session == "wayland"
    display = bool(os.environ.get("DISPLAY"))
    pynput_ok, pynput_reason = (True, "") if mock_input else _pynput_available()
    clipboard_ok, clipboard_reason, clipboard_backend = _clipboard_available()

    pointer_supported = pynput_ok
    pointer_reason = pynput_reason
    if system == "linux" and wayland and not mock_input:
        pointer_supported = False
        pointer_reason = "Wayland restricts remote input. Use X11 or the Remote Desktop portal."
    elif system == "linux" and not display and not mock_input:
        pointer_supported = False
        pointer_reason = "Desktop input requires DISPLAY."

    if system == "linux":
        screenshot = bool(_command_any("gnome-screenshot", "scrot", "import")) or (display and not wayland)
        audio = bool(_command_any("wpctl", "pactl", "amixer"))
        media = bool(_command_any("playerctl")) or pointer_supported
        windows = (not wayland) and (bool(_command_any("wmctrl", "xdotool")) or pointer_supported)
        recording = (not wayland) and bool(_command_any("simplescreenrecorder"))
        lock = bool(_command_any("loginctl", "xdg-screensaver", "gnome-screensaver-command"))
    elif system == "darwin":
        screenshot = bool(_command_any("screencapture"))
        audio = bool(_command_any("osascript"))
        media = pointer_supported
        windows = bool(_command_any("osascript"))
        recording = False  # Built-in recorder needs an interactive choice unless custom commands are set.
        lock = pointer_supported or bool(_command_any("pmset"))
    elif system == "windows":
        screenshot = True
        audio = True
        media = pointer_supported
        windows = True
        recording = pointer_supported
        lock = True
    else:
        screenshot = False
        audio = False
        media = pointer_supported
        windows = pointer_supported
        recording = False
        lock = pointer_supported

    capability_map = {
        "app_launch": Capability(True),
        "app_rotation": Capability(pointer_supported, pointer_reason, "best_effort"),
        "url_open": Capability(True),
        "path_open": Capability(**path_open_support(system=system)),
        "keyboard_input": Capability(pointer_supported, pointer_reason),
        "pointer_input": Capability(pointer_supported, pointer_reason),
        "screenshot": Capability(screenshot, "Screen capture unavailable." if not screenshot else ""),
        "screen_recording": Capability(
            recording,
            (
                "Set start and stop commands for recording on Wayland."
                if system == "linux" and wayland
                else "Set start and stop commands to enable recording."
            ) if not recording else "",
            "best_effort",
        ),
        "audio_control": Capability(
            audio,
            "Volume control unavailable." if not audio else "",
            "observed" if system == "windows" else "best_effort",
        ),
        "media_control": Capability(media, "Media controls unavailable." if not media else "", "best_effort"),
        "window_management": Capability(
            windows,
            (
                "Window controls unavailable on Wayland."
                if system == "linux" and wayland
                else "Window manager unavailable."
            ) if not windows else ("Allow Accessibility in macOS Settings." if system == "darwin" else ""),
            "best_effort",
        ),
        "virtual_desktop": Capability(pointer_supported, pointer_reason, "best_effort"),
        "pc_lock": Capability(lock, "Locking unavailable." if not lock else ""),
        "script_execution": Capability(True),
        "clipboard": Capability(clipboard_ok, clipboard_reason),
        "file_transfer": Capability(True),
        "joystick": Capability(True),
        "sensor": Capability(True, "Use HTTPS and allow sensor access in the browser.", "client_checked"),
    }
    result = {key: value.as_dict() for key, value in capability_map.items()}
    if clipboard_backend:
        result["clipboard"]["backend"] = clipboard_backend
    return result
