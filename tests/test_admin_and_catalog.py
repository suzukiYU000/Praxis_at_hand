from __future__ import annotations

from fastapi.testclient import TestClient

from praxis.catalog import ACTION_CATALOG


def test_catalog_contains_all_requested_initial_actions() -> None:
    types = {item["type"] for item in ACTION_CATALOG}
    assert {
        "app.launch",
        "app.rotate",
        "url.open",
        "path.open",
        "text.type",
        "screenshot.take",
        "recording.toggle",
        "audio.volume_delta",
        "audio.mute_toggle",
        "media.play_pause",
        "window.command",
        "desktop.switch",
        "pc.lock",
        "script.run",
    } <= types


def test_admin_state_has_capability_and_network_information(client: TestClient) -> None:
    response = client.get("/api/admin/state")
    assert response.status_code == 200
    payload = response.json()
    assert payload["capabilities"]["pointer_input"]["supported"] is True
    assert payload["server"]["mdns"]["hostname"].endswith(".local")
    assert payload["config"]["server"]["hide_unsupported_mobile_components"] is True
    assert isinstance(payload["applications"], list)
    assert "icon_directory" in payload["local_assets"]
    assert "script_directory" in payload["local_assets"]


def test_script_catalog_supports_local_shell_files_and_terminal() -> None:
    script = next(item for item in ACTION_CATALOG if item["type"] == "script.run")
    fields = {item["key"]: item for item in script["fields"]}
    assert fields["script_file"]["kind"] == "script"
    assert fields["run_in_terminal"]["kind"] == "boolean"


def test_admin_can_refresh_installed_application_candidates(client: TestClient) -> None:
    response = client.get("/api/admin/applications")
    assert response.status_code == 200
    assert isinstance(response.json()["applications"], list)


def test_pairing_qr_is_generated(client: TestClient) -> None:
    response = client.post("/api/admin/pairing", json={"advertise_host": "127.0.0.1"})
    assert response.status_code == 200
    payload = response.json()
    assert payload["url"].startswith("http://127.0.0.1:8765/pair/start?t=")
    assert payload["qr_data_url"].startswith("data:image/png;base64,")


def test_pairing_qr_opens_script_free_safari_start_page(client: TestClient) -> None:
    response = client.get("/pair/start?t=test-token%22%3E%3Cscript%3E")
    assert response.status_code == 200
    assert 'action="/pair"' in response.text
    assert 'value="test-token&quot;&gt;&lt;script&gt;"' in response.text
    assert 'content="1;url=/pair?t=test-token%22%3E%3Cscript%3E"' in response.text
    assert "<script" not in response.text
    assert "Safariで接続を開始" in response.text
    assert response.headers["cache-control"] == "no-store"
