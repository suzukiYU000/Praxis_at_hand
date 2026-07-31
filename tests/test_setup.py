from __future__ import annotations

import importlib.util
from pathlib import Path


def load_setup_module():
    path = Path(__file__).resolve().parents[1] / "setup.py"
    spec = importlib.util.spec_from_file_location("praxis_setup", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def create_project(tmp_path: Path, setup) -> tuple[Path, Path]:
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'test'\n", encoding="utf-8")
    uv = setup.bootstrap_uv_path(tmp_path)
    uv.parent.mkdir(parents=True)
    uv.write_text("", encoding="utf-8")
    return tmp_path, uv


def test_setup_uses_project_uv_when_system_uv_is_missing(tmp_path, monkeypatch) -> None:
    setup = load_setup_module()
    project, uv = create_project(tmp_path, setup)
    monkeypatch.setattr(setup.shutil, "which", lambda _command: None)
    calls = []

    setup.setup_environment(
        project,
        runner=lambda command, **kwargs: calls.append((command, kwargs)),
    )

    assert calls == [
        ([str(uv), "sync", "--no-dev"], {"check": True, "cwd": project})
    ]


def test_setup_dev_includes_development_dependencies(tmp_path, monkeypatch) -> None:
    setup = load_setup_module()
    project, uv = create_project(tmp_path, setup)
    monkeypatch.setattr(setup.shutil, "which", lambda _command: None)
    calls = []

    setup.setup_environment(
        project,
        include_dev=True,
        runner=lambda command, **kwargs: calls.append((command, kwargs)),
    )

    assert calls == [([str(uv), "sync"], {"check": True, "cwd": project})]


def test_setup_bootstraps_uv_into_project_directory(tmp_path, monkeypatch) -> None:
    setup = load_setup_module()
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'test'\n", encoding="utf-8")
    monkeypatch.setattr(setup.shutil, "which", lambda _command: None)
    calls = []

    def fake_runner(command, **kwargs):
        calls.append((command, kwargs))
        if command[1:4] == ["-m", "pip", "install"]:
            uv = setup.bootstrap_uv_path(tmp_path)
            uv.parent.mkdir(parents=True, exist_ok=True)
            uv.write_text("", encoding="utf-8")

    uv = setup.setup_environment(tmp_path, runner=fake_runner)

    assert uv == setup.bootstrap_uv_path(tmp_path)
    assert calls[0][0][:3] == [setup.sys.executable, "-m", "venv"]
    assert calls[1][0][-1] == setup.UV_REQUIREMENT
    assert calls[2][0] == [str(uv), "sync", "--no-dev"]


def test_setup_migrates_legacy_project_uv_directory(tmp_path) -> None:
    setup = load_setup_module()
    legacy = tmp_path / ("." + "local" + "deck-bootstrap")
    legacy.mkdir()
    marker = legacy / "marker"
    marker.write_text("existing uv environment", encoding="utf-8")

    setup.migrate_legacy_bootstrap(tmp_path)

    assert not legacy.exists()
    assert (tmp_path / setup.BOOTSTRAP_DIRECTORY / "marker").is_file()
