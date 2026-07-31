from __future__ import annotations

from pathlib import Path

from praxis import applications


def test_linux_application_candidates_ignore_hidden_entries(tmp_path: Path, monkeypatch) -> None:
    application_dir = tmp_path / "share/applications"
    application_dir.mkdir(parents=True)
    (application_dir / "visible.desktop").write_text(
        "[Desktop Entry]\nType=Application\nName=Visible App\nName[ja]=表示アプリ\nExec=visible %U\n",
        encoding="utf-8",
    )
    (application_dir / "hidden.desktop").write_text(
        "[Desktop Entry]\nType=Application\nName=Hidden App\nExec=hidden\nNoDisplay=true\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "share"))
    monkeypatch.setenv("XDG_DATA_DIRS", str(tmp_path / "empty"))
    monkeypatch.setattr(
        applications.shutil,
        "which",
        lambda name: "/usr/bin/gio" if name == "gio" else None,
    )

    candidates = applications.discover_applications()

    assert [(item.id, item.name) for item in candidates] == [
        ("linux-desktop:visible.desktop", "表示アプリ")
    ]


def test_application_launch_uses_rediscovered_safe_target(tmp_path: Path, monkeypatch) -> None:
    application_dir = tmp_path / "share/applications"
    application_dir.mkdir(parents=True)
    desktop_file = application_dir / "safe.desktop"
    desktop_file.write_text(
        "[Desktop Entry]\nType=Application\nName=Safe App\nExec=safe %U\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "share"))
    monkeypatch.setenv("XDG_DATA_DIRS", str(tmp_path / "empty"))
    monkeypatch.setattr(
        applications.shutil,
        "which",
        lambda name: "/usr/bin/gio" if name == "gio" else None,
    )
    calls = []
    monkeypatch.setattr(
        applications.subprocess,
        "Popen",
        lambda command, **kwargs: calls.append((command, kwargs)),
    )

    applications.launch_application("linux-desktop:safe.desktop")

    assert calls == [
        (
            ["/usr/bin/gio", "launch", str(desktop_file)],
            {"start_new_session": True},
        )
    ]
