from __future__ import annotations

import threading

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
