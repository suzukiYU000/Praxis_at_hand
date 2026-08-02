from __future__ import annotations

from types import SimpleNamespace

import pytest

from praxis import cli


def test_server_controller_requests_shutdown_and_restart() -> None:
    shutdown_server = SimpleNamespace(should_exit=False)
    shutdown = cli.ServerController()
    shutdown.attach(shutdown_server)

    shutdown.request("shutdown")

    assert shutdown_server.should_exit is True
    assert shutdown.restart_requested is False

    restart_server = SimpleNamespace(should_exit=False)
    restart = cli.ServerController()
    restart.attach(restart_server)

    restart.request("restart")

    assert restart_server.should_exit is True
    assert restart.restart_requested is True


def test_browser_opens_only_after_the_server_has_started(monkeypatch) -> None:
    opened: list[str] = []
    monkeypatch.setattr(cli.webbrowser, "open", opened.append)

    cli._open_browser_when_ready(
        SimpleNamespace(started=True, should_exit=False),
        "http://127.0.0.1:8765/admin",
    )
    cli._open_browser_when_ready(
        SimpleNamespace(started=False, should_exit=True),
        "http://127.0.0.1:9000/admin",
    )

    assert opened == ["http://127.0.0.1:8765/admin"]


def test_second_launch_opens_an_already_current_instance(monkeypatch) -> None:
    opened: list[str] = []
    monkeypatch.setattr(cli, "is_process_elevated", lambda: False)
    monkeypatch.setattr(cli, "build_identifier", lambda: "current-build")
    monkeypatch.setattr(cli, "_local_port_in_use", lambda _port: True)
    monkeypatch.setattr(
        cli,
        "_running_praxis_info",
        lambda _scheme, _port: {"build_id": "current-build"},
    )
    monkeypatch.setattr(cli.webbrowser, "open", opened.append)

    cli.main(["--no-terminal-qr"])

    assert opened == ["http://127.0.0.1:8765/admin"]


def test_second_launch_marks_an_old_instance_for_restart(monkeypatch) -> None:
    opened: list[str] = []
    monkeypatch.setattr(cli, "is_process_elevated", lambda: False)
    monkeypatch.setattr(cli, "build_identifier", lambda: "new-build")
    monkeypatch.setattr(cli, "_local_port_in_use", lambda _port: True)
    monkeypatch.setattr(
        cli,
        "_running_praxis_info",
        lambda _scheme, _port: {"build_id": "old-build"},
    )
    monkeypatch.setattr(cli.webbrowser, "open", opened.append)

    with pytest.raises(SystemExit) as exit_info:
        cli.main(["--no-terminal-qr"])

    assert exit_info.value.code == 2
    assert opened == ["http://127.0.0.1:8765/admin?restart-required=1"]
