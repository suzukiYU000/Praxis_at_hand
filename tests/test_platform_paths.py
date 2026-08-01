from __future__ import annotations

from pathlib import Path

import praxis.platform_paths as platform_paths


def test_linux_desktop_requires_an_opener_and_graphical_session(monkeypatch) -> None:
    monkeypatch.setattr(platform_paths.shutil, "which", lambda _name: "/usr/bin/xdg-open")

    supported = platform_paths.path_open_support(
        system="linux", environ={"WAYLAND_DISPLAY": "wayland-0"}
    )
    headless = platform_paths.path_open_support(system="linux", environ={})

    assert supported["supported"] is True
    assert headless["supported"] is False
    assert "デスクトップセッション" in headless["reason"]


def test_ios_is_explicitly_unsupported() -> None:
    support = platform_paths.path_open_support(system="ios", environ={})

    assert support["supported"] is False
    assert "対応していません" in support["reason"]


def test_macos_uses_the_system_open_command(tmp_path: Path, monkeypatch) -> None:
    calls: list[list[str]] = []

    class CompletedProcess:
        stderr = None

        @staticmethod
        def wait(*, timeout: float) -> int:
            assert timeout == 0.75
            return 0

    monkeypatch.setattr(
        platform_paths.shutil,
        "which",
        lambda name: "/usr/bin/open" if name == "open" else None,
    )
    monkeypatch.setattr(
        platform_paths.subprocess,
        "Popen",
        lambda command, **_kwargs: calls.append(command) or CompletedProcess(),
    )

    platform_paths.open_path(tmp_path, system="darwin")

    assert calls == [["/usr/bin/open", str(tmp_path)]]
