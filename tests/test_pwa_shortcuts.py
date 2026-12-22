"""Exercise the actual PC and phone routes without launching applications."""

from __future__ import annotations

import ipaddress
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from praxis import __version__, applications
from praxis.applications import ApplicationCandidate
from scripts.phone_setup import PhoneSetup

PC = "http://127.0.0.1:8875"
PHONE = "https://192.168.1.10:8880"
LOCAL = {"Origin": PC}
SETTINGS = "/setup/shortcuts"
MOBILE = "/api/mobile/shortcuts"
APP = "windows-shortcut:C:/Users/private/Notes.lnk"


@pytest.fixture
def paired_editor(tmp_path, monkeypatch):
    candidates = [ApplicationCandidate(APP, "Notes", "Start menu")]
    monkeypatch.setattr("praxis.app.discover_applications", lambda: candidates)
    monkeypatch.setattr("praxis.capabilities._tkinter_clipboard_available", lambda: False)
    setup = PhoneSetup(
        ipaddress.IPv4Interface("192.168.1.10/24"),
        8875,
        https_port=8880,
        pwa_only=True,
        directory=tmp_path,
        mock_input=True,
        certificate=b"test",
    )
    with TestClient(setup, base_url=PC, client=("127.0.0.1", 41000)) as pc:
        phone = TestClient(setup, base_url=PHONE, client=("192.168.1.11", 41001))
        assert pc.get(SETTINGS).status_code == 409
        pc.post("/setup/start", headers=LOCAL)
        code = pc.post("/setup/code", headers=LOCAL).json()["webCode"]
        token = phone.post("/api/pair-code", content=code, headers={"Origin": PHONE}).json()
        registration = phone.post("/api/pair", json=token).json()
        assert phone.get(MOBILE).status_code == 401
        session = registration["session_token"]
        phone.headers.update({"Authorization": f"Bearer {session}"})
        assert phone.get(MOBILE).status_code == 409
        try:
            with phone.websocket_connect(
                f"wss://192.168.1.10:8880/ws/mobile?session={session}"
            ) as ws:
                assert ws.receive_json()["payload"]["shortcuts"] == []
                yield setup, pc, phone, ws, candidates
        finally:
            phone.close()


def test_phone_and_pc_share_order_labels_and_launch_only_pinned_apps(paired_editor, monkeypatch):
    setup, pc, phone, ws, candidates = paired_editor
    launches = []
    monkeypatch.setattr("praxis.actions.launch_application", launches.append)
    assert pc.get("/setup/state").json()["version"] == __version__
    assert pc.get("/setup/shortcuts.js").status_code == 200
    assert phone.get("/static/shortcuts.css").status_code == 200
    initial = pc.get(SETTINGS).json()
    candidates.append(ApplicationCandidate("linux-desktop:other.desktop", "Other", "Apps"))
    editor = phone.get(MOBILE).json()
    assert [entry["name"] for entry in editor["apps"]] == ["Notes", "Other"]
    assert "private" not in str(editor)
    app = editor["apps"][0]["id"]
    control = editor["controls"][0]["id"]
    assert app.startswith("app:") and initial["revision"] == editor["revision"]
    pins = [{"id": app, "label": "Write"}, {"id": control, "label": "Next"}]
    response = phone.put(MOBILE, json={"revision": editor["revision"], "items": pins})
    assert response.status_code == 200
    assert "private" not in response.text
    assert response.json()["shortcuts"][0]["label"] == "Write"
    assert launches == []
    updated = pc.get(SETTINGS).json()
    assert updated["items"] == pins and updated["revision"] != initial["revision"]
    stale = {"revision": initial["revision"], "items": pins[::-1]}
    assert pc.put(SETTINGS, headers=LOCAL, json=stale).status_code == 409
    ws.send_json({"type": "action", "preset_id": editor["apps"][1]["id"]})
    assert ws.receive_json()["type"] == "error" and not launches
    ws.send_json({"type": "action", "preset_id": app, "variables": {"command": "invalid"}})
    assert ws.receive_json()["result"]["status"] == "ok"
    assert launches == [APP]
    other = {"revision": updated["revision"], "items": pins[::-1]}
    assert pc.put(SETTINGS, headers=LOCAL, json=other).status_code == 200
    assert ws.receive_json()["type"] == "config_changed"
    bootstrap = phone.get("/api/mobile/bootstrap").json()
    assert [pin["id"] for pin in bootstrap["shortcuts"]] == [control, app]
    assert phone.put(MOBILE, json=other).status_code == 409
    assert setup.web.state.runtime.store.config.find_preset(app) is None
    current = phone.get(MOBILE).json()
    assert phone.put(MOBILE, json={"revision": current["revision"], "items": pins[1:]}).is_success
    ws.send_json({"type": "action", "preset_id": app})
    assert ws.receive_json()["type"] == "error"
    assert launches == [APP]


def test_shortcuts_are_scoped_and_validated_atomically(paired_editor):
    setup, pc, phone, ws, candidates = paired_editor
    assert phone.get(SETTINGS).status_code == 404
    assert phone.get("/api/admin/shortcuts").status_code == 404
    assert pc.put(SETTINGS, headers={"Origin": PHONE}, json={}).status_code == 403
    assert pc.put(SETTINGS, json={}).status_code == 403
    assert pc.get(SETTINGS, headers={"Origin": PHONE}).status_code == 403
    data = phone.get(MOBILE).json()
    pin = {"id": data["apps"][0]["id"]}
    for items in (
        [],
        [pin] * 7,
        [pin, pin],
        [{"id": APP}],
        [{"id": "app:unknown"}],
        [dict(pin, command="invalid")],
        [dict(pin, label="a\nb")],
        [dict(pin, label="a" * 81)],
    ):
        assert phone.put(
            MOBILE, json={"revision": data["revision"], "items": items}
        ).status_code in (400, 409)
    assert phone.put(MOBILE, content="x" * 8193).status_code == 413
    candidates.clear()
    body = {"revision": data["revision"], "items": [pin]}
    assert phone.put(MOBILE, json=body).status_code == 409
    store = setup.web.state.runtime.store
    assert store.config.desktop_shortcuts == []
    store.mutate(lambda config: config.devices[0].permissions.clear())
    assert phone.get(MOBILE).status_code == 403
    assert phone.put(MOBILE, json=body).status_code == 403
    assert "shortcuts" not in phone.get("/api/mobile/bootstrap").json()
    ws.send_json({"type": "action", "preset_id": pin["id"]})
    assert ws.receive_json()["type"] == "error"


def test_shortcuts_persist_across_server_restart(tmp_path, monkeypatch):
    monkeypatch.setattr("praxis.capabilities._tkinter_clipboard_available", lambda: False)
    monkeypatch.setattr(
        "praxis.app.discover_applications",
        lambda: [ApplicationCandidate(APP, "Notes", "Start menu")],
    )
    setup = PhoneSetup(
        ipaddress.IPv4Interface("192.168.1.10/24"),
        8875,
        https_port=8880,
        pwa_only=True,
        directory=tmp_path,
        mock_input=True,
    )
    with TestClient(setup, base_url=PC, client=("127.0.0.1", 41000)) as pc:
        pc.post("/setup/start", headers=LOCAL)
        data = pc.get(SETTINGS).json()
        pins = [{"id": data["apps"][0]["id"], "label": "メモ"}]
        assert pc.put(
            SETTINGS, headers=LOCAL, json={"revision": data["revision"], "items": pins}
        ).is_success
        pc.post("/setup/stop", headers=LOCAL)
        pc.post("/setup/start", headers=LOCAL)
        assert pc.get(SETTINGS).json()["items"] == pins


def test_windows_user_and_shared_start_menu_entries(tmp_path, monkeypatch):
    for variable in ("APPDATA", "PROGRAMDATA"):
        folder = tmp_path / variable
        monkeypatch.setenv(variable, str(folder))
        programs = folder / "Microsoft/Windows/Start Menu/Programs/Tools"
        programs.mkdir(parents=True)
        (programs / f"{variable}.lnk").touch()
        (programs / "ignore.exe").touch()
    assert {item.candidate.name for item in applications._windows_targets()} == {
        "APPDATA",
        "PROGRAMDATA",
    }


def test_pwa_version_matches_package_and_changelog():
    root = Path(__file__).resolve().parents[1]
    assert f'version = "{__version__}"' in (root / "pyproject.toml").read_text(encoding="utf-8")
    lock = (root / "uv.lock").read_text(encoding="utf-8")
    assert f'name = "praxis"\nversion = "{__version__}"' in lock
    assert f"## {__version__} " in (root / "docs/PWA_CHANGELOG.md").read_text(encoding="utf-8")


def test_linux_candidates_skip_broken_hidden_and_missing_entries(tmp_path, monkeypatch):
    home, system = tmp_path / "user", tmp_path / "system"
    home.mkdir()
    system.mkdir()
    monkeypatch.setattr(applications, "_linux_application_directories", lambda: [home, system])
    monkeypatch.setattr(
        applications.shutil, "which", lambda cmd: "/bin/gio" if cmd == "gio" else None
    )
    for directory, filename, extra in (
        (home, "hidden", "Hidden=true"),
        (system, "hidden", ""),
        (system, "broken", "NoDisplay=???"),
        (system, "missing", "TryExec=not-installed"),
        (system, "available", ""),
    ):
        (directory / (filename + ".desktop")).write_text(
            f"[Desktop Entry]\nType=Application\nName={filename}\nExec=demo\n{extra}\n",
            encoding="utf-8",
        )
    assert [item.candidate.name for item in applications._linux_targets()] == ["available"]
