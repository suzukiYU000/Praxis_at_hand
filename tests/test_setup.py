from __future__ import annotations

import importlib.util
import subprocess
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
    assert (project / ".venv" / setup.SYNC_STAMP).is_file()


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
    assert (project / ".venv" / setup.SYNC_STAMP).is_file()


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


def test_setup_can_use_standard_venv_without_uv(tmp_path) -> None:
    setup = load_setup_module()
    (tmp_path / "pyproject.toml").write_text(
        "[project]\nname = 'test'\nversion = '0.1.0'\n",
        encoding="utf-8",
    )
    calls = []

    def fake_runner(command, **kwargs):
        calls.append((command, kwargs))
        if command[1:3] == ["-m", "venv"]:
            python = setup.environment_python_path(tmp_path)
            python.parent.mkdir(parents=True, exist_ok=True)
            python.write_text("", encoding="utf-8")

    uv = setup.setup_environment(tmp_path, prefer_uv=False, runner=fake_runner)

    python = setup.environment_python_path(tmp_path)
    assert uv is None
    assert calls[0][0] == [setup.sys.executable, "-m", "venv", str(tmp_path / ".venv")]
    assert calls[1][0] == [
        str(python),
        "-m",
        "pip",
        "install",
        "--disable-pip-version-check",
        "--editable",
        str(tmp_path),
    ]
    assert (tmp_path / ".venv" / setup.SYNC_STAMP).is_file()


def test_setup_falls_back_to_pip_when_uv_sync_fails(tmp_path, monkeypatch) -> None:
    setup = load_setup_module()
    project, uv = create_project(tmp_path, setup)
    monkeypatch.setattr(setup.shutil, "which", lambda _command: str(uv))
    calls = []

    def fake_runner(command, **kwargs):
        calls.append((command, kwargs))
        if command[:2] == [str(uv), "sync"]:
            raise subprocess.CalledProcessError(1, command)
        if command[1:3] == ["-m", "venv"]:
            python = setup.environment_python_path(project)
            python.parent.mkdir(parents=True, exist_ok=True)
            python.write_text("", encoding="utf-8")

    result = setup.setup_environment(project, runner=fake_runner)

    assert result is None
    assert calls[0][0] == [str(uv), "sync", "--no-dev"]
    assert calls[-1][0][1:4] == ["-m", "pip", "install"]


def test_pip_fallback_can_include_development_dependencies(tmp_path) -> None:
    setup = load_setup_module()
    (tmp_path / "pyproject.toml").write_text(
        "[project]\nname = 'test'\nversion = '0.1.0'\n",
        encoding="utf-8",
    )
    python = setup.environment_python_path(tmp_path)
    python.parent.mkdir(parents=True, exist_ok=True)
    python.write_text("", encoding="utf-8")
    calls = []

    setup.setup_environment_with_pip(
        tmp_path,
        include_dev=True,
        runner=lambda command, **kwargs: calls.append((command, kwargs)),
    )

    assert calls[0][0][-len(setup.PIP_DEV_REQUIREMENTS) :] == list(
        setup.PIP_DEV_REQUIREMENTS
    )


def test_setup_migrates_legacy_project_uv_directory(tmp_path) -> None:
    setup = load_setup_module()
    legacy = tmp_path / ("." + "local" + "deck-bootstrap")
    legacy.mkdir()
    marker = legacy / "marker"
    marker.write_text("existing uv environment", encoding="utf-8")

    setup.migrate_legacy_bootstrap(tmp_path)

    assert not legacy.exists()
    assert (tmp_path / setup.BOOTSTRAP_DIRECTORY / "marker").is_file()


def test_firewall_setup_reuses_running_environment_without_sync(tmp_path, monkeypatch) -> None:
    setup = load_setup_module()
    project, uv = create_project(tmp_path, setup)
    monkeypatch.setattr(setup.shutil, "which", lambda _command: str(uv))
    calls = []

    def fake_runner(command, **kwargs):
        calls.append((command, kwargs))
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

    result = setup.reusable_environment_uv(project, runner=fake_runner)

    assert result == uv
    assert calls == [
        (
            [str(uv), "run", "--no-sync", "python", "-c", "import praxis"],
            {
                "check": False,
                "cwd": project,
                "capture_output": True,
                "text": True,
            },
        )
    ]


def test_firewall_setup_syncs_when_existing_environment_is_unusable(tmp_path, monkeypatch) -> None:
    setup = load_setup_module()
    project, uv = create_project(tmp_path, setup)
    monkeypatch.setattr(setup.shutil, "which", lambda _command: str(uv))

    result = setup.reusable_environment_uv(
        project,
        runner=lambda command, **kwargs: subprocess.CompletedProcess(command, 1),
    )

    assert result is None


def test_windows_firewall_rule_is_limited_to_program_port_lan_and_tailscale(tmp_path) -> None:
    setup = load_setup_module()
    program = tmp_path / "python.exe"

    script = setup.windows_firewall_script(program, 8765)

    assert "New-NetFirewallRule" in script
    assert "-LocalPort 8765" in script
    assert "-RemoteAddress LocalSubnet,100.64.0.0/10" in script
    assert f"-Program '{program}'" in script
    assert "-Profile Any" in script


def test_linux_firewall_probe_adds_the_tailscale_range_when_active(tmp_path) -> None:
    setup = load_setup_module()
    calls = []

    def fake_runner(command, **kwargs):
        calls.append((command, kwargs))
        return subprocess.CompletedProcess(
            command,
            0,
            stdout='["100.64.0.0/10"]',
            stderr="",
        )

    assert setup.linux_local_subnets(tmp_path, None, runner=fake_runner) == [
        "100.64.0.0/10"
    ]
    assert "100.64.0.0/10" in calls[0][0][-1]


def test_windows_firewall_configuration_uses_uac_when_not_elevated(tmp_path, monkeypatch) -> None:
    setup = load_setup_module()
    calls = []
    monkeypatch.setattr(setup.shutil, "which", lambda command: f"C:/Windows/{command}")

    setup.configure_windows_firewall(
        tmp_path / "python.exe",
        8765,
        elevated=False,
        runner=lambda command, **kwargs: calls.append((command, kwargs)),
    )

    command, kwargs = calls[0]
    assert "-Verb RunAs" in command[-1]
    assert "-EncodedCommand" in command[-1]
    assert kwargs == {"check": True}


def test_ufw_rules_are_limited_to_detected_local_subnets() -> None:
    setup = load_setup_module()

    commands = setup.linux_firewall_commands(
        "ufw", 8765, ["192.168.3.0/24", "10.0.0.0/24"], privilege_prefix=["sudo"]
    )

    assert commands == [
        [
            "sudo",
            "ufw",
            "allow",
            "from",
            "192.168.3.0/24",
            "to",
            "any",
            "port",
            "8765",
            "proto",
            "tcp",
            "comment",
            "Praxis",
        ],
        [
            "sudo",
            "ufw",
            "allow",
            "from",
            "10.0.0.0/24",
            "to",
            "any",
            "port",
            "8765",
            "proto",
            "tcp",
            "comment",
            "Praxis",
        ],
    ]


def test_firewalld_rules_are_permanent_and_reloaded() -> None:
    setup = load_setup_module()

    commands = setup.linux_firewall_commands(
        "firewalld", 8765, ["192.168.3.0/24"], privilege_prefix=["sudo"]
    )

    assert commands[0][:3] == ["sudo", "firewall-cmd", "--permanent"]
    assert 'source address="192.168.3.0/24"' in commands[0][-1]
    assert 'port port="8765"' in commands[0][-1]
    assert commands[-1] == ["sudo", "firewall-cmd", "--reload"]
