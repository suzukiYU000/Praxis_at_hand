from __future__ import annotations

from conftest import pair_device
from fastapi.testclient import TestClient


def test_pair_resume_and_bootstrap(client: TestClient, app) -> None:
    paired = pair_device(client, app, name="My iPhone")
    assert paired["device_secret"]

    headers = {"Authorization": f"Bearer {paired['session_token']}"}
    bootstrap = client.get("/api/mobile/bootstrap", headers=headers)
    assert bootstrap.status_code == 200
    payload = bootstrap.json()
    assert payload["device"]["name"] == "My iPhone"
    assert payload["profiles"]
    assert "keyboard" not in {component["type"] for profile in payload["profiles"] for workspace in profile["workspaces"] for component in workspace["components"]}

    resumed = client.post(
        "/api/resume",
        json={"device_id": paired["device_id"], "device_secret": paired["device_secret"]},
    )
    assert resumed.status_code == 200
    assert resumed.json()["session_token"] != paired["session_token"]
    assert resumed.json()["device_secret"] is None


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
    response = client.post(
        "/api/resume",
        json={"device_id": paired["device_id"], "device_secret": "wrong"},
    )
    assert response.status_code == 401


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
