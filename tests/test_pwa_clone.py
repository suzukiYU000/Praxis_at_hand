from __future__ import annotations

import ipaddress

from fastapi.testclient import TestClient

from scripts import phone_setup as module

PC = "http://127.0.0.1:8875"
SECURE = "https://192.168.1.10:8880"
ORIGIN = {"Origin": PC}


def client(setup, *, pc=False, secure=False):
    assert pc != secure
    return TestClient(
        setup,
        base_url=PC if pc else SECURE,
        client=("127.0.0.1" if pc else "192.168.1.11", 40850),
    )


def test_clone_installs_without_enrolling_and_omits_screen(tmp_path, monkeypatch):
    monkeypatch.setattr("praxis.capabilities._tkinter_clipboard_available", lambda: False)
    setup = module.PhoneSetup(
        ipaddress.IPv4Interface("192.168.1.10/24"),
        8875,
        https_port=8880,
        pwa_only=True,
        directory=tmp_path,
        mock_input=True,
        certificate=b"public cert",
    )
    with client(setup, pc=True) as pc:
        state = pc.post("/setup/start", headers=ORIGIN).json()
        assert state["pwaOnly"] and state["installQR"]
        assert not any(state[key] for key in ("webCode", "webQR", "hasAPK", "apkQR"))
        assert setup.web.state.runtime.pair_tokens.current() is None
        phone = client(setup, secure=True)
        assert phone.get("/static/add.html").status_code == 200
        page = phone.get("/mobile?check=1").text
        assert "data-code-only" in page and 'id="codeForm" hidden' not in page
        assert "displayButton" not in page and "/static/display" not in page
        assert "/static/display" not in phone.get("/sw.js").text
        for path in ["/display", "/api/mobile/display/sources", "/static/display.js"]:
            assert phone.get(path).status_code == 404
        for path in ["/setup/pc", "/setup/pair", "/setup/renew"]:
            assert pc.post(path, headers=ORIGIN).status_code == 404
        code = pc.post("/setup/code", headers=ORIGIN).json()["webCode"]
        assert len(code) == 8
        answer = phone.post("/api/pair-code", content=code, headers={"Origin": SECURE})
        token = answer.json()["pair_token"]
        paired = phone.post("/api/pair", json={"pair_token": token}).json()
        assert paired["bootstrap"]["server"]["copy_selection"]
        with phone.websocket_connect(
            f"wss://192.168.1.10:8880/ws/mobile?session={paired['session_token']}"
        ) as ws:
            assert ws.receive_json()["type"] == "bootstrap"
            ws.send_json({"type": "display_open"})
            assert ws.receive_json()["type"] == "error"
            ws.send_json({"type": "heartbeat"})
            assert ws.receive_json()["type"] == "heartbeat"
        permissions = paired["bootstrap"]["device"]["permissions"]
        assert "file.upload" not in permissions and "file.download" not in permissions
        for path in (
            "/api/mobile/files",
            "/api/watch/session",
            "/api/mobile/watch-session",
            "/docs",
        ):
            assert phone.get(path).status_code == 404
        assert pc.get("/setup/state").json()["canForget"]
        assert phone.post("/setup/forget", headers=ORIGIN).status_code == 404
        assert pc.post("/setup/forget").status_code == 403
        assert pc.post("/setup/forget", headers=ORIGIN).status_code == 200
        assert not setup.web
        assert not pc.post("/setup/start", headers=ORIGIN).json()["canForget"]
        assert (
            phone.post(
                "/api/resume",
                json={
                    "device_id": paired["device_id"],
                    "device_secret": paired["device_secret"],
                },
            ).status_code
            == 401
        )
