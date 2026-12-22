from __future__ import annotations

import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Protocol


class InputBackend(Protocol):
    def move_relative(self, dx: float, dy: float) -> None: ...
    def click(self, button: str = "left") -> None: ...
    def button_down(self, button: str = "left") -> None: ...
    def button_up(self, button: str = "left") -> None: ...
    def scroll(self, dx: float, dy: float) -> None: ...
    def zoom(self, steps: int) -> None: ...
    def hotkey(self, *keys: str) -> None: ...
    def type_text(self, text: str, interval: float = 0.0) -> None: ...
    def edit_text(self, delete_before: int, text: str) -> None: ...
    def start_activity_monitor(self, callback: Callable[[str], None]) -> None: ...
    def stop_activity_monitor(self) -> None: ...
    def held_input_counts(self) -> dict[str, int]: ...
    def release_all(self) -> None: ...


@dataclass
class MockInputBackend:
    events: list[tuple] = field(default_factory=list)
    pressed_buttons: set[str] = field(default_factory=set)
    pressed_keys: set[str] = field(default_factory=set)
    activity_callback: Callable[[str], None] | None = None

    def move_relative(self, dx: float, dy: float) -> None:
        self.events.append(("move", round(dx, 4), round(dy, 4)))

    def click(self, button: str = "left") -> None:
        self.events.append(("click", button))

    def button_down(self, button: str = "left") -> None:
        self.pressed_buttons.add(button)
        self.events.append(("down", button))

    def button_up(self, button: str = "left") -> None:
        self.pressed_buttons.discard(button)
        self.events.append(("up", button))

    def scroll(self, dx: float, dy: float) -> None:
        self.events.append(("scroll", round(dx, 4), round(dy, 4)))

    def zoom(self, steps: int) -> None:
        self.events.append(("zoom", steps))

    def hotkey(self, *keys: str) -> None:
        self.events.append(("hotkey", *keys))

    def type_text(self, text: str, interval: float = 0.0) -> None:
        self.events.append(("type", text, interval))

    def edit_text(self, delete_before: int, text: str) -> None:
        self.events.append(("edit_text", delete_before, text))

    def start_activity_monitor(self, callback: Callable[[str], None]) -> None:
        self.activity_callback = callback

    def stop_activity_monitor(self) -> None:
        self.activity_callback = None

    def notify_activity(self, reason: str = "pointer") -> None:
        if self.activity_callback:
            self.activity_callback(reason)

    def held_input_counts(self) -> dict[str, int]:
        return {
            "pointer_buttons": len(self.pressed_buttons),
            "keyboard_keys": len(self.pressed_keys),
        }

    def release_all(self) -> None:
        for button in sorted(self.pressed_buttons):
            self.events.append(("up", button))
        self.pressed_buttons.clear()
        self.pressed_keys.clear()
        self.events.append(("release_all",))


class PynputInputBackend:
    _KEY_MAP = {
        "alt": "alt",
        "alt_l": "alt_l",
        "ctrl": "ctrl",
        "ctrl_l": "ctrl_l",
        "shift": "shift",
        "cmd": "cmd",
        "win": "cmd",
        "left": "left",
        "right": "right",
        "up": "up",
        "down": "down",
        "tab": "tab",
        "enter": "enter",
        "space": "space",
        "backspace": "backspace",
        "delete": "delete",
        "media_play_pause": "media_play_pause",
        "media_volume_up": "media_volume_up",
        "media_volume_down": "media_volume_down",
        "media_volume_mute": "media_volume_mute",
    }

    def __init__(self) -> None:
        from pynput import keyboard, mouse

        self.keyboard_module = keyboard
        self.mouse_module = mouse
        self.keyboard = keyboard.Controller()
        self.mouse = mouse.Controller()
        self._pressed_buttons: set[str] = set()
        self._pressed_keys: list[object] = []
        self._move_remainder = (0.0, 0.0)
        self._scroll_remainder = (0.0, 0.0)
        self._zoom_modifier = "cmd" if sys.platform == "darwin" else "ctrl"
        self._relative_display = None
        try:
            from Xlib.display import Display

            self._relative_display = Display()
        except Exception:
            self._relative_display = None
        self._lock = threading.RLock()
        self._mouse_activity_listener = None
        self._keyboard_activity_listener = None
        self._ignore_activity_until = 0.0

    def _button(self, name: str):
        return getattr(self.mouse_module.Button, name)

    def _key(self, name: str):
        mapped = self._KEY_MAP.get(name, name)
        if hasattr(self.keyboard_module.Key, mapped):
            return getattr(self.keyboard_module.Key, mapped)
        if len(mapped) == 1:
            return mapped
        raise ValueError(f"Unknown key: {name}")

    def move_relative(self, dx: float, dy: float) -> None:
        with self._lock:
            total_x = dx + self._move_remainder[0]
            total_y = dy + self._move_remainder[1]
            pixel_x = int(round(total_x))
            pixel_y = int(round(total_y))
            self._move_remainder = (total_x - pixel_x, total_y - pixel_y)
            if not pixel_x and not pixel_y:
                return
            if self._relative_display is not None:
                try:
                    self._relative_display.warp_pointer(pixel_x, pixel_y)
                    self._relative_display.flush()
                    return
                except Exception:
                    self._relative_display = None
            x, y = self.mouse.position
            self.mouse.position = (x + pixel_x, y + pixel_y)

    def click(self, button: str = "left") -> None:
        with self._lock:
            self.mouse.click(self._button(button), 1)

    def button_down(self, button: str = "left") -> None:
        with self._lock:
            if button not in self._pressed_buttons:
                self.mouse.press(self._button(button))
                self._pressed_buttons.add(button)

    def button_up(self, button: str = "left") -> None:
        with self._lock:
            if button in self._pressed_buttons:
                self.mouse.release(self._button(button))
                self._pressed_buttons.discard(button)

    def scroll(self, dx: float, dy: float) -> None:
        with self._lock:
            total_x = dx + self._scroll_remainder[0]
            total_y = dy + self._scroll_remainder[1]
            step_x = int(round(total_x))
            step_y = int(round(total_y))
            self._scroll_remainder = (total_x - step_x, total_y - step_y)
            if step_x or step_y:
                self.mouse.scroll(step_x, step_y)

    def zoom(self, steps: int) -> None:
        shortcut_key = "=" if steps > 0 else "-"
        for _ in range(min(abs(steps), 4)):
            self.hotkey(self._zoom_modifier, shortcut_key)

    def hotkey(self, *keys: str) -> None:
        resolved = [self._key(key) for key in keys]
        with self._lock:
            self._ignore_activity_until = time.monotonic() + 0.15
            try:
                for key in resolved:
                    self.keyboard.press(key)
                    self._pressed_keys.append(key)
                time.sleep(0.025)
            finally:
                for key in reversed(resolved):
                    try:
                        self.keyboard.release(key)
                    finally:
                        if key in self._pressed_keys:
                            self._pressed_keys.remove(key)

    def type_text(self, text: str, interval: float = 0.0) -> None:
        with self._lock:
            self._ignore_activity_until = time.monotonic() + 0.15
            if interval <= 0:
                self.keyboard.type(text)
                return
            for char in text:
                self.keyboard.type(char)
                time.sleep(interval)

    def edit_text(self, delete_before: int, text: str) -> None:
        """Replace the tail previously entered by the mobile keyboard atomically."""
        with self._lock:
            self._ignore_activity_until = time.monotonic() + 0.15
            backspace = self._key("backspace")
            for _ in range(max(0, delete_before)):
                self.keyboard.press(backspace)
                self.keyboard.release(backspace)

            # Controller.type does not handle control characters consistently on
            # every desktop. Send Enter and Tab as real keys while retaining the
            # existing Unicode text path for ordinary characters.
            normalized = text.replace("\r\n", "\n").replace("\r", "\n")
            chunk: list[str] = []
            for char in normalized:
                if char not in {"\n", "\t"}:
                    chunk.append(char)
                    continue
                if chunk:
                    self.keyboard.type("".join(chunk))
                    chunk.clear()
                key = self._key("enter" if char == "\n" else "tab")
                self.keyboard.press(key)
                self.keyboard.release(key)
            if chunk:
                self.keyboard.type("".join(chunk))

    def start_activity_monitor(self, callback: Callable[[str], None]) -> None:
        """Observe desktop actions that can move focus away from the synced field."""
        self.stop_activity_monitor()
        shortcut_modifiers: set[object] = set()
        modifier_keys = {
            getattr(self.keyboard_module.Key, name, None)
            for name in (
                "alt",
                "alt_l",
                "alt_r",
                "cmd",
                "cmd_l",
                "cmd_r",
                "ctrl",
                "ctrl_l",
                "ctrl_r",
            )
        }
        modifier_keys.discard(None)

        def on_click(_x, _y, _button, pressed) -> None:
            if pressed:
                callback("pointer")

        def on_press(key) -> None:
            if time.monotonic() < self._ignore_activity_until:
                return
            if key in modifier_keys:
                shortcut_modifiers.add(key)
                return
            if key in {self.keyboard_module.Key.tab, self.keyboard_module.Key.esc}:
                callback("focus_key")
                return
            if shortcut_modifiers:
                char = getattr(key, "char", None)
                if char is None and isinstance(key, str) and len(key) == 1:
                    char = key
                if isinstance(char, str) and len(char) == 1 and 1 <= ord(char) <= 26:
                    char = chr(ord("a") + ord(char) - 1)
                char = char.lower() if isinstance(char, str) else ""
                if char in {"v", "x", "y", "z"} or key in {
                    getattr(self.keyboard_module.Key, "backspace", None),
                    getattr(self.keyboard_module.Key, "delete", None),
                }:
                    callback("text_key")
                elif char not in {"a", "c"}:
                    callback("focus_key")
                return
            ignored = {
                getattr(self.keyboard_module.Key, name, None)
                for name in (
                    "alt",
                    "alt_l",
                    "alt_r",
                    "cmd",
                    "cmd_l",
                    "cmd_r",
                    "ctrl",
                    "ctrl_l",
                    "ctrl_r",
                    "shift",
                    "shift_l",
                    "shift_r",
                    "left",
                    "right",
                    "up",
                    "down",
                    "home",
                    "end",
                    "page_up",
                    "page_down",
                )
            }
            if key not in ignored:
                callback("text_key")

        def on_release(key) -> None:
            shortcut_modifiers.discard(key)

        try:
            self._mouse_activity_listener = self.mouse_module.Listener(on_click=on_click)
            self._keyboard_activity_listener = self.keyboard_module.Listener(
                on_press=on_press,
                on_release=on_release,
            )
            self._mouse_activity_listener.start()
            self._keyboard_activity_listener.start()
        except Exception:
            self.stop_activity_monitor()

    def stop_activity_monitor(self) -> None:
        for listener_name in ("_mouse_activity_listener", "_keyboard_activity_listener"):
            listener = getattr(self, listener_name, None)
            if listener is not None:
                try:
                    listener.stop()
                except Exception:
                    pass
            setattr(self, listener_name, None)

    def held_input_counts(self) -> dict[str, int]:
        with self._lock:
            return {
                "pointer_buttons": len(self._pressed_buttons),
                "keyboard_keys": len(self._pressed_keys),
            }

    def release_all(self) -> None:
        with self._lock:
            for button in list(self._pressed_buttons):
                try:
                    self.mouse.release(self._button(button))
                except Exception:
                    pass
            self._pressed_buttons.clear()
            for key in reversed(self._pressed_keys):
                try:
                    self.keyboard.release(key)
                except Exception:
                    pass
            self._pressed_keys.clear()
