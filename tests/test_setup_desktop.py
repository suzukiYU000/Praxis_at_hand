from __future__ import annotations

import importlib.util
import sys
from pathlib import Path


def load_setup_module():
    path = Path(__file__).resolve().parents[1] / "setup_desktop.py"
    spec = importlib.util.spec_from_file_location("setup_desktop", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_linux_setup_creates_executable_desktop_entry(tmp_path: Path) -> None:
    setup = load_setup_module()
    project = tmp_path / "Praxis"
    (project / "scripts").mkdir(parents=True)
    (project / "scripts" / "run.sh").write_text("#!/bin/sh\n", encoding="utf-8")
    desktop = tmp_path / "Desktop"

    target = setup.setup_desktop(project, system_name="linux", target_directory=desktop)

    content = target.read_text(encoding="utf-8")
    assert target == desktop / "Praxis.desktop"
    assert "Type=Application" in content
    assert f'Exec="{project / "scripts" / "run.sh"}"' in content
    assert f"Path={project}" in content
    assert f"Icon={project / 'src' / 'praxis' / 'static' / 'icon-512.png'}" in content
    assert "Terminal=false" in content
    assert target.stat().st_mode & 0o111


def test_windows_shortcut_command_uses_run_ps1(tmp_path: Path) -> None:
    setup = load_setup_module()
    project = tmp_path / "Praxis"
    target = tmp_path / "Desktop" / "Praxis.lnk"

    command = setup.windows_shortcut_command(project, target, "powershell.exe")

    assert "WScript.Shell" in command
    assert str(project / "scripts" / "run.ps1") in command
    assert str(target) in command
    assert str(project / "assets" / "brand" / "praxis-icon.ico") in command
    assert "WorkingDirectory" in command
    assert "-WindowStyle" in command
    assert "Hidden" in command
    assert "-NoExit" not in command


def test_icon_launchers_run_the_prepared_praxis_environment_directly() -> None:
    project = Path(__file__).resolve().parents[1]
    linux = (project / "scripts" / "run.sh").read_text(encoding="utf-8")
    windows = (project / "scripts" / "run.ps1").read_text(encoding="utf-8")

    assert 'praxis_command="$project_root/.venv/bin/praxis"' in linux
    assert 'exec "$praxis_command" "$@"' in linux
    assert '".venv\\Scripts\\praxis.exe"' in windows
    assert "& $PraxisCommand @args" in windows
    assert "run --no-dev praxis" not in linux
    assert "run --no-dev praxis" not in windows


def test_setup_remove_is_idempotent(tmp_path: Path) -> None:
    setup = load_setup_module()
    desktop = tmp_path / "Desktop"
    desktop.mkdir()
    target = desktop / "Praxis.desktop"
    target.write_text("old", encoding="utf-8")

    assert setup.setup_desktop(
        tmp_path, system_name="linux", target_directory=desktop, remove=True
    ) == target
    assert not target.exists()
    setup.setup_desktop(tmp_path, system_name="linux", target_directory=desktop, remove=True)


def test_setup_replaces_legacy_desktop_shortcut(tmp_path: Path) -> None:
    setup = load_setup_module()
    project = tmp_path / "Praxis_by_phone"
    (project / "scripts").mkdir(parents=True)
    (project / "scripts" / "run.sh").write_text("#!/bin/sh\n", encoding="utf-8")
    desktop = tmp_path / "Desktop"
    desktop.mkdir()
    legacy_name = "Local" + "Deck.desktop"
    legacy = desktop / legacy_name
    legacy.write_text("old shortcut", encoding="utf-8")

    target = setup.setup_desktop(project, system_name="linux", target_directory=desktop)

    assert target == desktop / "Praxis.desktop"
    assert not legacy.exists()


def test_main_runs_environment_setup_before_creating_shortcut(monkeypatch) -> None:
    setup = load_setup_module()
    calls = []
    target = Path("/tmp/Praxis.desktop")
    monkeypatch.setattr(sys, "argv", ["setup_desktop.py"])
    monkeypatch.setattr(
        setup.subprocess,
        "run",
        lambda command, **kwargs: calls.append((command, kwargs)),
    )
    monkeypatch.setattr(setup, "setup_desktop", lambda *_args, **_kwargs: target)

    assert setup.main() == 0

    project_root = Path(setup.__file__).resolve().parent
    assert calls == [
        (
            [setup.sys.executable, str(project_root / "setup.py")],
            {"check": True, "cwd": project_root},
        )
    ]
