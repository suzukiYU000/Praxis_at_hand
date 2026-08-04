from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

import praxis.app as app_module
from praxis.catalog import ACTION_CATALOG
from praxis.config_store import ConfigStore
from praxis.network import NetworkAddress
from praxis.platform_paths import PathOpenUnavailableError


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
    assert payload["server"]["pairing_token_expires_at"] is None
    assert isinstance(payload["applications"], list)
    assert "icon_directory" in payload["local_assets"]
    assert "script_directory" in payload["local_assets"]
    assert payload["server"]["version"]
    assert payload["server"]["build_id"]
    assert payload["server"]["instance_id"]


def test_public_info_identifies_the_running_build(client: TestClient) -> None:
    payload = client.get("/api/info").json()

    assert payload["application"] == "praxis"
    assert payload["version"]
    assert payload["build_id"]
    assert payload["instance_id"]


def test_admin_can_request_a_graceful_restart(client: TestClient, app) -> None:
    requested: list[str] = []
    app.state.runtime.lifecycle_handler = requested.append

    response = client.post("/api/admin/lifecycle", json={"action": "restart"})

    assert response.status_code == 202
    assert response.json()["action"] == "restart"
    assert requested == ["restart"]
    assert app.state.runtime.lifecycle_action == "restart"
    repeated = client.post("/api/admin/lifecycle", json={"action": "shutdown"})
    assert repeated.status_code == 409


def test_admin_lifecycle_requires_a_managed_server(client: TestClient) -> None:
    response = client.post("/api/admin/lifecycle", json={"action": "shutdown"})

    assert response.status_code == 503
    assert "この起動方法" in response.json()["detail"]


def test_script_catalog_supports_local_shell_files_and_terminal() -> None:
    script = next(item for item in ACTION_CATALOG if item["type"] == "script.run")
    fields = {item["key"]: item for item in script["fields"]}
    assert fields["script_file"]["kind"] == "script"
    assert fields["run_in_terminal"]["kind"] == "boolean"


def test_screenshot_catalog_exposes_project_relative_save_directory() -> None:
    screenshot = next(item for item in ACTION_CATALOG if item["type"] == "screenshot.take")
    fields = {item["key"]: item for item in screenshot["fields"]}
    assert fields["save_directory"]["default"] == "share"
    assert "Praxisプロジェクト" in fields["save_directory"]["help"]


def test_admin_can_refresh_installed_application_candidates(client: TestClient) -> None:
    response = client.get("/api/admin/applications")
    assert response.status_code == 200
    assert isinstance(response.json()["applications"], list)


def test_admin_api_requires_its_ephemeral_page_token(app) -> None:
    with TestClient(app) as raw_client:
        denied = raw_client.get("/api/admin/state")
        allowed = raw_client.get(
            "/api/admin/state",
            headers={"X-Praxis-Admin-Token": app.state.runtime.admin_token},
        )

    assert denied.status_code == 403
    assert allowed.status_code == 200


def test_admin_rejects_dns_rebinding_and_cross_site_requests(client: TestClient) -> None:
    hostile_host = client.get(
        "/api/admin/state", headers={"Host": "attacker.example"}
    )
    hostile_origin = client.post(
        "/api/admin/pairing",
        headers={"Origin": "https://attacker.example"},
        json={"advertise_host": "127.0.0.1"},
    )
    cross_site = client.post(
        "/api/admin/pairing",
        headers={"Sec-Fetch-Site": "cross-site"},
        json={"advertise_host": "127.0.0.1"},
    )

    assert hostile_host.status_code == 403
    assert hostile_origin.status_code == 403
    assert cross_site.status_code == 403


def test_admin_page_embeds_token_without_putting_it_in_the_url(client: TestClient, app) -> None:
    response = client.get("/admin")

    assert response.status_code == 200
    assert app.state.runtime.admin_token in response.text
    assert "{{ADMIN_TOKEN}}" not in response.text
    assert app.state.runtime.admin_token not in str(response.url)


def test_admin_can_open_resolved_transfer_directory(
    client: TestClient, monkeypatch
) -> None:
    opened: list[Path] = []
    monkeypatch.setattr(app_module, "open_path", opened.append)

    response = client.post("/api/admin/open-share")

    assert response.status_code == 200
    resolved = Path(response.json()["path"])
    assert opened == [resolved]
    assert resolved.is_dir()


def test_open_share_failure_is_reported_without_stopping_the_server(
    client: TestClient, monkeypatch
) -> None:
    def unavailable(_path: Path) -> None:
        raise PathOpenUnavailableError("GUIセッションがありません。")

    monkeypatch.setattr(app_module, "open_path", unavailable)

    response = client.post("/api/admin/open-share")

    assert response.status_code == 200
    assert response.json() == {
        "status": "unavailable",
        "path": "",
        "message": "GUIセッションがありません。",
    }
    assert client.get("/api/admin/state").status_code == 200


def test_haptic_test_requires_an_active_phone(client: TestClient) -> None:
    response = client.post("/api/admin/test-haptics")
    assert response.status_code == 409
    assert response.json()["detail"] == "接続中のスマートフォンがありません。"


def test_pairing_qr_is_generated(client: TestClient) -> None:
    response = client.post("/api/admin/pairing", json={"advertise_host": "127.0.0.1"})
    assert response.status_code == 200
    payload = response.json()
    assert payload["url"].startswith("http://127.0.0.1:8765/pair?t=")
    assert payload["qr_data_url"].startswith("data:image/png;base64,")
    assert client.app.state.runtime.store.config.server.preferred_advertise_host == "127.0.0.1"

    repeated = client.post(
        "/api/admin/pairing", json={"advertise_host": "127.0.0.1"}
    ).json()
    assert repeated["url"] == payload["url"]
    assert repeated["expires_at"] == payload["expires_at"]


def test_app_reuses_the_last_working_host_after_restart(
    tmp_path: Path,
    monkeypatch,
) -> None:
    data_dir = tmp_path / "data"
    store = ConfigStore(data_dir)
    store.mutate(
        lambda config: setattr(
            config.server,
            "preferred_advertise_host",
            "192.168.3.180",
        )
    )
    monkeypatch.setattr(
        app_module,
        "discover_ipv4_addresses",
        lambda: [
            NetworkAddress(interface="wlp3s0", address="192.168.3.180", kind="wifi"),
            NetworkAddress(interface="enp2s0", address="192.168.2.36", kind="ethernet"),
        ],
    )

    restarted = app_module.create_app(
        data_dir=data_dir,
        project_dir=tmp_path / "project",
        advertise_host=None,
        mock_input=True,
        testing=True,
        enable_mdns=False,
    )

    assert restarted.state.runtime.advertise_host == "192.168.3.180"
    assert restarted.state.runtime.preferred_advertise_host == "192.168.3.180"


def test_active_tailscale_route_is_selectable_for_the_qr(
    tmp_path: Path,
    monkeypatch,
) -> None:
    routes = [
        NetworkAddress(interface="wlp3s0", address="192.168.3.180", kind="wifi"),
        NetworkAddress(
            interface="tailscale0",
            address="100.84.152.65",
            kind="tailscale",
            prefix_length=32,
            network="100.84.152.65/32",
        ),
        NetworkAddress(interface="docker0", address="172.17.0.1", kind="virtual"),
    ]
    monkeypatch.setattr(app_module, "discover_ipv4_addresses", lambda: routes)
    application = app_module.create_app(
        data_dir=tmp_path / "data",
        project_dir=tmp_path / "project",
        advertise_host="192.168.3.180",
        mock_input=True,
        testing=True,
        enable_mdns=False,
    )

    with TestClient(application) as tailscale_client:
        tailscale_client.headers.update(
            {"X-Praxis-Admin-Token": application.state.runtime.admin_token}
        )
        state = tailscale_client.get("/api/admin/state").json()
        pairing = tailscale_client.post(
            "/api/admin/pairing",
            json={"advertise_host": "100.84.152.65"},
        ).json()

    addresses = {item["address"]: item for item in state["network_addresses"]}
    assert addresses["100.84.152.65"]["kind"] == "tailscale"
    assert addresses["100.84.152.65"]["pairing_eligible"] is True
    assert addresses["172.17.0.1"]["pairing_eligible"] is False
    assert pairing["url"].startswith("http://100.84.152.65:8765/pair?t=")
    assert application.state.runtime.preferred_advertise_host == "100.84.152.65"


def test_stopped_tailscale_route_falls_back_to_an_active_lan_route(
    tmp_path: Path,
    monkeypatch,
) -> None:
    routes = [
        NetworkAddress(interface="wlp3s0", address="192.168.3.180", kind="wifi"),
        NetworkAddress(interface="tailscale0", address="100.84.152.65", kind="tailscale"),
    ]
    monkeypatch.setattr(app_module, "discover_ipv4_addresses", lambda: list(routes))
    application = app_module.create_app(
        data_dir=tmp_path / "data",
        project_dir=tmp_path / "project",
        advertise_host="100.84.152.65",
        mock_input=True,
        testing=True,
        enable_mdns=False,
    )
    application.state.runtime.store.mutate(
        lambda config: setattr(
            config.server,
            "preferred_advertise_host",
            "100.84.152.65",
        )
    )

    routes.pop()

    assert application.state.runtime.preferred_advertise_host == "192.168.3.180"
    assert application.state.runtime.pairing_base_url == "http://192.168.3.180:8765"


def test_pairing_qr_opens_script_free_safari_start_page(client: TestClient, app) -> None:
    token = app.state.runtime.pair_tokens.issue(30)
    response = client.get(f"/pair/start?t={token.value}")
    assert response.status_code == 200
    assert 'action="/pair"' in response.text
    assert f'value="{token.value}"' in response.text
    assert f'content="1;url=/pair?t={token.value}"' in response.text
    assert "<script" not in response.text
    assert "Safariで接続を開始" in response.text
    assert response.headers["cache-control"] == "no-store"

    rejected = client.get("/pair/start?t=test-token%22%3E%3Cscript%3E")
    assert rejected.status_code == 401
    assert "<script" not in rejected.text
    assert "test-token" not in rejected.text
