from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Protocol


class InputBackend(Protocol):
    def move_relative(self, dx: float, dy: float) -> None: ...
    def click(self, button: str = "left") -> None: ...
    def button_down(self, button: str = "left") -> None: ...
    def button_up(self, button: str = "left") -> None: ...
    def scroll(self, dx: float, dy: float) -> None: ...
    def hotkey(self, *keys: str) -> None: ...
    def type_text(self, text: str, interval: float = 0.0) -> None: ...
    def release_all(self) -> None: ...


@dataclass
class MockInputBackend:
    events: list[tuple] = field(default_factory=list)
    pressed_buttons: set[str] = field(default_factory=set)
    pressed_keys: set[str] = field(default_factory=set)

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

    def hotkey(self, *keys: str) -> None:
        self.events.append(("hotkey", *keys))

    def type_text(self, text: str, interval: float = 0.0) -> None:
        self.events.append(("type", text, interval))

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
        self._relative_display = None
        try:
            from Xlib.display import Display

            self._relative_display = Display()
        except Exception:
            self._relative_display = None
        self._lock = threading.RLock()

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

    def hotkey(self, *keys: str) -> None:
        resolved = [self._key(key) for key in keys]
        with self._lock:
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
            if interval <= 0:
                self.keyboard.type(text)
                return
            for char in text:
                self.keyboard.type(char)
                time.sleep(interval)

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
