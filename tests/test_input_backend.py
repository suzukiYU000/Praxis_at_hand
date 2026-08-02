from __future__ import annotations

import threading
from types import SimpleNamespace

from praxis.input_backend import PynputInputBackend


class FakeRelativeDisplay:
    def __init__(self) -> None:
        self.moves: list[tuple[int, int]] = []
        self.flushes = 0

    def warp_pointer(self, dx: int, dy: int) -> None:
        self.moves.append((dx, dy))

    def flush(self) -> None:
        self.flushes += 1


class PositionMustNotBeRead:
    @property
    def position(self):
        raise AssertionError("高速相対移動では現在座標を問い合わせない")


class ScrollRecorder:
    def __init__(self) -> None:
        self.events: list[tuple[int, int]] = []

    def scroll(self, dx: int, dy: int) -> None:
        self.events.append((dx, dy))


class KeyboardRecorder:
    def __init__(self) -> None:
        self.events: list[tuple[str, str]] = []

    def press(self, key: str) -> None:
        self.events.append(("press", key))

    def release(self, key: str) -> None:
        self.events.append(("release", key))

    def type(self, text: str) -> None:
        self.events.append(("type", text))


class ActivityListener:
    def __init__(self, **callbacks) -> None:
        self.callbacks = callbacks
        self.started = False

    def start(self) -> None:
        self.started = True

    def stop(self) -> None:
        self.started = False


def test_x11_relative_pointer_keeps_subpixel_remainder_without_position_queries() -> None:
    backend = PynputInputBackend.__new__(PynputInputBackend)
    backend._lock = threading.RLock()
    backend._move_remainder = (0.0, 0.0)
    backend._relative_display = FakeRelativeDisplay()
    backend.mouse = PositionMustNotBeRead()

    for _ in range(5):
        backend.move_relative(0.4, 0.0)

    assert backend._relative_display.moves == [(1, 0), (1, 0)]
    assert backend._relative_display.flushes == 2
    assert abs(backend._move_remainder[0]) < 1e-9


def test_scroll_keeps_fractional_remainder_until_it_reaches_one_step() -> None:
    backend = PynputInputBackend.__new__(PynputInputBackend)
    backend._lock = threading.RLock()
    backend._scroll_remainder = (0.0, 0.0)
    backend.mouse = ScrollRecorder()

    for _ in range(5):
        backend.scroll(0.0, 0.2)

    assert backend.mouse.events == [(0, 1)]
    assert abs(backend._scroll_remainder[1]) < 1e-9


def test_keyboard_tail_edit_sends_backspace_enter_and_tab_as_real_keys() -> None:
    backend = PynputInputBackend.__new__(PynputInputBackend)
    backend._lock = threading.RLock()
    backend._ignore_activity_until = 0.0
    backend.keyboard = KeyboardRecorder()
    backend.keyboard_module = SimpleNamespace(
        Key=SimpleNamespace(backspace="BACKSPACE", enter="ENTER", tab="TAB")
    )

    backend.edit_text(2, "hello\nworld\t!")

    assert backend.keyboard.events == [
        ("press", "BACKSPACE"),
        ("release", "BACKSPACE"),
        ("press", "BACKSPACE"),
        ("release", "BACKSPACE"),
        ("type", "hello"),
        ("press", "ENTER"),
        ("release", "ENTER"),
        ("type", "world"),
        ("press", "TAB"),
        ("release", "TAB"),
        ("type", "!"),
    ]


def test_activity_monitor_refreshes_for_text_and_resets_for_shortcuts() -> None:
    backend = PynputInputBackend.__new__(PynputInputBackend)
    backend._ignore_activity_until = 0.0
    backend._mouse_activity_listener = None
    backend._keyboard_activity_listener = None
    key = SimpleNamespace(
        tab="TAB",
        esc="ESC",
        ctrl="CTRL",
        ctrl_l="CTRL_L",
        backspace="BACKSPACE",
        delete="DELETE",
    )
    backend.keyboard_module = SimpleNamespace(Key=key, Listener=ActivityListener)
    backend.mouse_module = SimpleNamespace(Listener=ActivityListener)
    reasons: list[str] = []

    backend.start_activity_monitor(reasons.append)
    listener = backend._keyboard_activity_listener
    listener.callbacks["on_press"]("a")
    listener.callbacks["on_press"]("CTRL")
    listener.callbacks["on_press"]("l")
    listener.callbacks["on_release"]("CTRL")
    listener.callbacks["on_press"]("CTRL")
    listener.callbacks["on_press"]("v")
    listener.callbacks["on_release"]("CTRL")
    listener.callbacks["on_press"]("TAB")

    assert reasons == ["text_key", "focus_key", "text_key", "focus_key"]
