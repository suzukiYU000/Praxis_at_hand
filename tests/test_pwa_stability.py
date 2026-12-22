"""In-process checks only. Never attach to the user's active Praxis server."""

import io
import ipaddress
import sys

import pytest
from fastapi.testclient import TestClient

from scripts import phone_setup, uv_bootstrap

PC = "http://127.0.0.1:8875"
PHONE = "https://192.168.1.10:8880"
LOCAL = {"Origin": PC}
ORIGIN = {"Origin": PHONE}


@pytest.fixture
def pair(tmp_path, monkeypatch):
    monkeypatch.setattr("praxis.capabilities._tkinter_clipboard_available", lambda: False)
    setup = phone_setup.PhoneSetup(
        ipaddress.IPv4Interface("192.168.1.10/24"),
        8875,
        https_port=8880,
        pwa_only=True,
        directory=tmp_path,
        mock_input=True,
        certificate=b"test",
    )
    with TestClient(setup, base_url=PC, client=("127.0.0.1", 41200)) as desktop:
        phone = TestClient(setup, base_url=PHONE, client=("192.168.1.11", 41201))
        assert desktop.post("/setup/start", headers=LOCAL).status_code == 200
        try:
            yield setup, desktop, phone
        finally:
            phone.close()


def test_resume_after_repeated_disconnect_and_stop(pair):
    _, pc, phone = pair
    code = pc.post("/setup/code", headers=LOCAL).json()["webCode"]
    response = phone.post("/api/pair-code", content=code, headers=ORIGIN)
    assert response.status_code == 200
    assert phone.post("/api/pair-code", content=code, headers=ORIGIN).status_code == 410
    registration = phone.post("/api/pair", json=response.json()).json()
    credentials = {k: registration[k] for k in ("device_id", "device_secret")}
    assert phone.post("/api/pair", json=response.json()).status_code == 401
    for turn in range(20):
        if turn % 4 == 0:
            assert pc.post("/setup/stop", headers=LOCAL).status_code == 200
            assert phone.get("/mobile").status_code == 404
            assert pc.post("/setup/start", headers=LOCAL).status_code == 200
        resumed = phone.post("/api/resume", json=credentials)
        assert resumed.status_code == 200
        session = resumed.json()["session_token"]
        with phone.websocket_connect(f"wss://192.168.1.10:8880/ws/mobile?session={session}") as ws:
            assert ws.receive_json()["type"] == "bootstrap"
            for _ in range(50):
                ws.send_json({"type": "heartbeat"})
                assert ws.receive_json()["type"] == "heartbeat"
        assert not pc.get("/setup/state").json()["connected"]


def test_code_expiry_revocation_and_attempt_limit(pair):
    setup, pc, phone = pair
    assert phone.get("/setup/state").status_code == 404
    assert phone.post("/setup/code", headers=LOCAL).status_code == 404
    assert pc.post("/setup/code", headers=ORIGIN).status_code == 403

    def issue():
        return pc.post("/setup/code", headers=LOCAL).json()["webCode"]

    def enter(code):
        return phone.post("/api/pair-code", content=code, headers=ORIGIN).status_code

    code = issue()
    setup.code_until = 0
    assert enter(code) == 410
    code = issue()
    wrong = f"{(int(code) + 1) % 100000000:08d}"
    assert [enter(wrong) for _ in range(5)] == [401, 401, 401, 401, 410]
    assert enter(code) == 410
    code = issue()
    pc.post("/setup/stop", headers=LOCAL)
    pc.post("/setup/start", headers=LOCAL)
    assert enter(code) == 410


def test_check_does_not_start_server_or_touch_profile(tmp_path, monkeypatch, capsys):
    def forbidden(*args, **kwargs):
        pytest.fail("A setup check must not start the service or touch the profile.")

    for name in ("prepare_tls", "create_app", "serve", "user_data_dir", "PhoneSetup"):
        monkeypatch.setattr(phone_setup, name, forbidden)
    monkeypatch.setattr(phone_setup, "lan_addresses", lambda: [])
    monkeypatch.setattr(phone_setup.platform, "system", lambda: "Linux")
    monkeypatch.setenv("XDG_SESSION_TYPE", "wayland")
    monkeypatch.setattr(sys, "argv", ["phone_setup", "--pwa-only", "--check"])
    monkeypatch.chdir(tmp_path)
    phone_setup.main()
    report = capsys.readouterr().out
    assert "No eligible LAN" in report and "X11" in report
    assert not list(tmp_path.iterdir())


def test_bootstrap_with_a_legacy_windows_output_encoding(tmp_path, monkeypatch):
    project = tmp_path / "自分のPC"
    uv = uv_bootstrap.bootstrap_uv_path(project)

    def fake_install(command, **kwargs):
        if command[1:4] == ["-m", "pip", "install"]:
            uv.parent.mkdir(parents=True)
            uv.touch()

    with io.TextIOWrapper(io.BytesIO(), encoding="cp1252", errors="strict") as console:
        with monkeypatch.context() as patch:
            patch.setattr(sys, "stdout", console)
            assert uv_bootstrap.bootstrap_uv(project, runner=fake_install) == uv
        assert b".praxis-bootstrap" in console.buffer.getvalue()
