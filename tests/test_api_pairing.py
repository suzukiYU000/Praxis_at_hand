from __future__ import annotations

from datetime import datetime, timedelta, timezone

from conftest import pair_device
from fastapi.testclient import TestClient


def test_pair_resume_and_bootstrap(client: TestClient, app) -> None:
    paired = pair_device(client, app, name="My iPhone")
    assert paired["device_secret"]
    assert paired["bootstrap"]["device"]["name"] == "My iPhone"

    headers = {"Authorization": f"Bearer {paired['session_token']}"}
    bootstrap = client.get("/api/mobile/bootstrap", headers=headers)
    assert bootstrap.status_code == 200
    payload = bootstrap.json()
    assert payload["device"]["name"] == "My iPhone"
    assert payload["profiles"]
    assert "keyboard" in {component["type"] for profile in payload["profiles"] for workspace in profile["workspaces"] for component in workspace["components"]}
    assert "input.keyboard" in payload["device"]["permissions"]

    resumed = client.post(
        "/api/resume",
        json={
            "device_id": paired["device_id"],
            "device_secret": paired["device_secret"],
            "pair_token": app.state.runtime.pair_tokens.issue(300).value,
        },
    )
    assert resumed.status_code == 200
    assert resumed.json()["session_token"] != paired["session_token"]
    assert resumed.json()["device_secret"] is None
    assert resumed.json()["bootstrap"]["device"]["name"] == "My iPhone"


def test_pairing_token_cannot_be_reused(client: TestClient, app) -> None:
    runtime = app.state.runtime
    token = runtime.pair_tokens.issue(300)
    request = {
        "pair_token": token.value,
        "device_name": "phone",
        "platform": "test",
        "user_agent": "pytest",
    }
    assert client.post("/api/pair", json=request).status_code == 200
    assert client.post("/api/pair", json=request).status_code == 401


def test_wrong_remembered_secret_is_rejected(client: TestClient, app) -> None:
    paired = pair_device(client, app)
    token = app.state.runtime.pair_tokens.issue(300)
    response = client.post(
        "/api/resume",
        json={
            "device_id": paired["device_id"],
            "device_secret": "wrong",
            "pair_token": token.value,
        },
    )
    assert response.status_code == 401
    assert app.state.runtime.pair_tokens.verify(token.value)


def test_remembered_device_can_reload_without_qr_within_one_hour(client: TestClient, app) -> None:
    paired = pair_device(client, app)
    credentials = {
        "device_id": paired["device_id"],
        "device_secret": paired["device_secret"],
    }

    first = client.post("/api/resume", json=credentials)
    assert first.status_code == 200
    assert first.json()["device_secret"] is None

    second = client.post("/api/resume", json=credentials)
    assert second.status_code == 200


def test_reload_resume_expires_after_one_hour_and_fresh_qr_still_works(
    client: TestClient, app
) -> None:
    paired = pair_device(client, app)
    credentials = {
        "device_id": paired["device_id"],
        "device_secret": paired["device_secret"],
    }

    def expire_reload_window(config) -> None:
        device = config.find_device(paired["device_id"])
        assert device is not None
        device.last_seen_at = (datetime.now(timezone.utc) - timedelta(hours=1, seconds=1)).isoformat()

    app.state.runtime.store.mutate(expire_reload_window)
    expired = client.post("/api/resume", json=credentials)
    assert expired.status_code == 401
    assert "1時間" in expired.json()["detail"]
    assert client.post("/api/resume", json={**credentials, "pair_token": "wrong"}).status_code == 401

    token = app.state.runtime.pair_tokens.issue(300)
    request = {**credentials, "pair_token": token.value}
    assert client.post("/api/resume", json=request).status_code == 200
    assert client.post("/api/resume", json=request).status_code == 401


def test_ordinary_url_cannot_open_mobile_control_page(client: TestClient, app) -> None:
    assert client.get("/").status_code == 401
    assert client.get("/pair").status_code == 401
    assert client.get("/pair?t=wrong").status_code == 401
    remembered_shell = client.get("/mobile")
    assert remembered_shell.status_code == 200
    assert "workspace" in remembered_shell.text

    token = app.state.runtime.pair_tokens.issue(300)
    response = client.get(f"/pair?t={token.value}")
    assert response.status_code == 200
    assert "workspace" in response.text


def test_profile_switch_is_manual_and_persisted(client: TestClient, app) -> None:
    paired = pair_device(client, app)
    config = app.state.runtime.store.config
    target = config.profiles[-1].id
    headers = {"Authorization": f"Bearer {paired['session_token']}"}
    response = client.post("/api/mobile/profile", headers=headers, json={"profile_id": target})
    assert response.status_code == 200
    assert app.state.runtime.store.config.find_device(paired["device_id"]).active_profile_id == target


def test_admin_page_is_localhost_only(tmp_path) -> None:
    from praxis.app import create_app

    application = create_app(
        data_dir=tmp_path / "restricted",
        advertise_host="127.0.0.1",
        mock_input=True,
        testing=False,
        enable_mdns=False,
    )
    with TestClient(application) as external_client:
        assert external_client.get("/admin").status_code == 403
