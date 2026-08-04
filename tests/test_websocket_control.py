from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

from conftest import pair_device
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from praxis.models import Permission
from praxis.network import NetworkAddress


def test_prebootstrapped_mobile_socket_skips_the_duplicate_payload(
    client: TestClient, app
) -> None:
    paired = pair_device(client, app)

    with client.websocket_connect(
        f"/ws/mobile?session={paired['session_token']}&bootstrapped=1"
    ) as websocket:
        assert websocket.receive_json() == {"type": "connected"}


def test_successful_mobile_route_becomes_the_preferred_pairing_route(
    client: TestClient, app, monkeypatch
) -> None:
    paired = pair_device(client, app)
    wifi_host = "192.168.3.180"
    monkeypatch.setattr(
        "praxis.app.discover_ipv4_addresses",
        lambda: [NetworkAddress("wlp3s0", wifi_host, "wifi", 22, "192.168.0.0/22")],
    )

    with client.websocket_connect(
        f"/ws/mobile?session={paired['session_token']}",
        headers={"host": f"{wifi_host}:8765"},
    ) as websocket:
        assert websocket.receive_json()["type"] == "bootstrap"
        state = client.get("/api/admin/state").json()
        assert state["server"]["preferred_advertise_host"] == wifi_host

    pairing = client.post("/api/admin/pairing", json={}).json()
    assert pairing["url"].startswith(f"http://{wifi_host}:8765/pair?t=")
    assert app.state.runtime.store.config.server.preferred_advertise_host == wifi_host


def test_admin_can_request_and_receive_a_phone_haptic_test(client: TestClient, app) -> None:
    paired = pair_device(client, app)
    with client.websocket_connect(f"/ws/mobile?session={paired['session_token']}") as websocket:
        assert websocket.receive_json()["type"] == "bootstrap"
        with ThreadPoolExecutor(max_workers=1) as executor:
            response_future = executor.submit(client.post, "/api/admin/test-haptics")
            request = websocket.receive_json()
            assert request["type"] == "haptic_test"
            websocket.send_json(
                {
                    "type": "haptic_test_result",
                    "request_id": request["request_id"],
                    "supported": True,
                    "accepted": True,
                    "user_activated": True,
                }
            )
            response = response_future.result(timeout=5)
    assert response.status_code == 200
    assert response.json()["status"] == "accepted"


def test_pointer_press_is_released_on_disconnect(client: TestClient, app) -> None:
    paired = pair_device(client, app)
    backend = app.state.runtime.input_backend

    with client.websocket_connect(f"/ws/mobile?session={paired['session_token']}") as websocket:
        assert websocket.receive_json()["type"] == "bootstrap"
        websocket.send_json({"type": "pointer_down", "button": "left"})
        websocket.send_json({"type": "heartbeat"})
        assert websocket.receive_json()["type"] == "heartbeat"
        assert "left" in backend.pressed_buttons

    assert not backend.pressed_buttons
    assert ("up", "left") in backend.events
    assert backend.events[-1] == ("release_all",)


def test_registered_action_executes_and_returns_feedback(client: TestClient, app) -> None:
    paired = pair_device(client, app)
    backend = app.state.runtime.input_backend
    with client.websocket_connect(f"/ws/mobile?session={paired['session_token']}") as websocket:
        websocket.receive_json()
        websocket.send_json({"type": "action", "request_id": "r1", "preset_id": "action_media"})
        message = websocket.receive_json()
        assert message["type"] == "action_result"
        assert message["result"]["status"] == "ok"
        assert message["result"]["state_quality"] == "best_effort"
    assert ("hotkey", "media_play_pause") in backend.events


def test_native_mobile_keyboard_sends_tail_edits_to_the_active_pc_field(
    client: TestClient, app, monkeypatch
) -> None:
    paired = pair_device(client, app)
    backend = app.state.runtime.input_backend
    keyboard_component = next(
        component
        for profile in app.state.runtime.store.config.profiles
        for workspace in profile.workspaces
        for component in workspace.components
        if component.type == "keyboard"
    )
    app.state.runtime.capabilities["clipboard"] = {"supported": True}

    async def capture_active_text() -> str:
        return "existing"

    async def edit_active_text(delete_before: int, text: str) -> None:
        backend.edit_text(delete_before, text)

    monkeypatch.setattr(app.state.runtime.actions, "capture_active_text", capture_active_text)
    monkeypatch.setattr(app.state.runtime.actions, "edit_active_text", edit_active_text)

    with client.websocket_connect(f"/ws/mobile?session={paired['session_token']}") as websocket:
        websocket.receive_json()
        websocket.send_json(
            {
                "type": "keyboard_activate",
                "request_id": "keyboard_sync_1",
                "session_id": "session_1",
                "component_id": keyboard_component.id,
                "keyboard_sync_protocol": 2,
            }
        )
        synced = websocket.receive_json()
        assert synced["type"] == "keyboard_value"
        assert synced["text"] == "existing"
        websocket.send_json(
            {
                "type": "keyboard_edit",
                "request_id": "keyboard_1",
                "session_id": "session_1",
                "component_id": keyboard_component.id,
                "base_state_version": 0,
                "state_version": 1,
                "delete_before": 0,
                "text": "hello",
                "retained_text": "existing",
                "removed_text": "",
            }
        )
        first_applied = websocket.receive_json()
        assert first_applied["type"] == "keyboard_edit_applied"
        assert first_applied["state_version"] == 1
        websocket.send_json(
            {
                "type": "keyboard_edit",
                "request_id": "keyboard_2",
                "session_id": "session_1",
                "component_id": keyboard_component.id,
                "base_state_version": 1,
                "state_version": 2,
                "delete_before": 5,
                "text": "world\n",
                "retained_text": "existing",
                "removed_text": "hello",
            }
        )
        second_applied = websocket.receive_json()
        assert second_applied["type"] == "keyboard_edit_applied"
        assert second_applied["state_version"] == 2
        websocket.send_json({"type": "heartbeat"})
        assert websocket.receive_json()["type"] == "heartbeat"

    assert ("edit_text", 0, "hello") in backend.events
    assert ("edit_text", 5, "world\n") in backend.events


def test_legacy_mobile_keyboard_edit_remains_usable_during_rolling_update(
    client: TestClient, app, monkeypatch
) -> None:
    paired = pair_device(client, app)
    backend = app.state.runtime.input_backend
    keyboard_component = next(
        component
        for profile in app.state.runtime.store.config.profiles
        for workspace in profile.workspaces
        for component in workspace.components
        if component.type == "keyboard"
    )
    app.state.runtime.capabilities["clipboard"] = {"supported": True}

    async def capture_active_text() -> str:
        return "legacy"

    async def edit_active_text(delete_before: int, text: str) -> None:
        backend.edit_text(delete_before, text)

    monkeypatch.setattr(app.state.runtime.actions, "capture_active_text", capture_active_text)
    monkeypatch.setattr(app.state.runtime.actions, "edit_active_text", edit_active_text)

    with client.websocket_connect(f"/ws/mobile?session={paired['session_token']}") as websocket:
        bootstrap = websocket.receive_json()
        assert bootstrap["payload"]["server"]["keyboard_sync_protocol"] == 2
        websocket.send_json(
            {
                "type": "keyboard_activate",
                "request_id": "legacy_keyboard_sync",
                "session_id": "legacy_session",
                "component_id": keyboard_component.id,
            }
        )
        assert websocket.receive_json()["text"] == "legacy"
        websocket.send_json(
            {
                "type": "keyboard_edit",
                "request_id": "legacy_keyboard_edit",
                "session_id": "legacy_session",
                "component_id": keyboard_component.id,
                "delete_before": 0,
                "text": " input",
            }
        )
        websocket.send_json({"type": "heartbeat"})
        assert websocket.receive_json()["type"] == "heartbeat"

    assert ("edit_text", 0, " input") in backend.events


def test_desktop_typing_refreshes_the_active_mobile_keyboard(
    client: TestClient, app, monkeypatch
) -> None:
    paired = pair_device(client, app)
    keyboard_component = next(
        component
        for profile in app.state.runtime.store.config.profiles
        for workspace in profile.workspaces
        for component in workspace.components
        if component.type == "keyboard"
    )
    app.state.runtime.capabilities["clipboard"] = {"supported": True}
    values = iter(("before", "PCで入力した内容"))

    async def capture_active_text() -> str:
        return next(values)

    monkeypatch.setattr(app.state.runtime.actions, "capture_active_text", capture_active_text)

    with client.websocket_connect(f"/ws/mobile?session={paired['session_token']}") as websocket:
        websocket.receive_json()
        websocket.send_json(
            {
                "type": "keyboard_activate",
                "request_id": "keyboard_sync_desktop",
                "session_id": "session_desktop",
                "component_id": keyboard_component.id,
                "keyboard_sync_protocol": 2,
            }
        )
        initial = websocket.receive_json()
        assert initial["text"] == "before"
        app.state.runtime.input_backend.notify_activity("text_key")
        refreshed = websocket.receive_json()

    assert refreshed == {
        "type": "keyboard_value",
        "session_id": "session_desktop",
        "text": "PCで入力した内容",
        "source": "desktop",
        "state_version": 1,
    }


def test_keyboard_state_version_conflict_resets_without_applying_edit(
    client: TestClient, app, monkeypatch
) -> None:
    paired = pair_device(client, app)
    backend = app.state.runtime.input_backend
    keyboard_component = next(
        component
        for profile in app.state.runtime.store.config.profiles
        for workspace in profile.workspaces
        for component in workspace.components
        if component.type == "keyboard"
    )
    app.state.runtime.capabilities["clipboard"] = {"supported": True}

    async def capture_active_text() -> str:
        return "base"

    async def edit_active_text(delete_before: int, text: str) -> None:
        backend.edit_text(delete_before, text)

    monkeypatch.setattr(app.state.runtime.actions, "capture_active_text", capture_active_text)
    monkeypatch.setattr(app.state.runtime.actions, "edit_active_text", edit_active_text)

    with client.websocket_connect(f"/ws/mobile?session={paired['session_token']}") as websocket:
        websocket.receive_json()
        websocket.send_json(
            {
                "type": "keyboard_activate",
                "request_id": "keyboard_sync_conflict",
                "session_id": "session_conflict",
                "component_id": keyboard_component.id,
                "keyboard_sync_protocol": 2,
            }
        )
        assert websocket.receive_json()["state_version"] == 0
        app.state.runtime.active_keyboard_state_version = 1
        websocket.send_json(
            {
                "type": "keyboard_edit",
                "request_id": "keyboard_conflict_edit",
                "session_id": "session_conflict",
                "component_id": keyboard_component.id,
                "base_state_version": 0,
                "state_version": 1,
                "delete_before": 0,
                "text": "phone",
                "retained_text": "base",
                "removed_text": "",
            }
        )
        reset = websocket.receive_json()

    assert reset["type"] == "keyboard_reset"
    assert reset["reason"] == "conflict"
    assert ("edit_text", 0, "phone") not in backend.events


def test_keyboard_delta_mismatch_resets_without_applying_edit(
    client: TestClient, app, monkeypatch
) -> None:
    paired = pair_device(client, app)
    backend = app.state.runtime.input_backend
    keyboard_component = next(
        component
        for profile in app.state.runtime.store.config.profiles
        for workspace in profile.workspaces
        for component in workspace.components
        if component.type == "keyboard"
    )
    app.state.runtime.capabilities["clipboard"] = {"supported": True}

    async def capture_active_text() -> str:
        return "authoritative"

    monkeypatch.setattr(app.state.runtime.actions, "capture_active_text", capture_active_text)

    with client.websocket_connect(f"/ws/mobile?session={paired['session_token']}") as websocket:
        websocket.receive_json()
        websocket.send_json(
            {
                "type": "keyboard_activate",
                "request_id": "keyboard_sync_invalid",
                "session_id": "session_invalid",
                "component_id": keyboard_component.id,
                "keyboard_sync_protocol": 2,
            }
        )
        assert websocket.receive_json()["state_version"] == 0
        websocket.send_json(
            {
                "type": "keyboard_edit",
                "request_id": "keyboard_invalid_edit",
                "session_id": "session_invalid",
                "component_id": keyboard_component.id,
                "base_state_version": 0,
                "state_version": 1,
                "delete_before": 0,
                "text": "phone",
                "retained_text": "stale",
                "removed_text": "",
            }
        )
        reset = websocket.receive_json()

    assert reset["type"] == "keyboard_reset"
    assert reset["reason"] == "invalid_edit"
    assert ("edit_text", 0, "phone") not in backend.events


def test_desktop_focus_activity_resets_the_active_mobile_keyboard(
    client: TestClient, app, monkeypatch
) -> None:
    paired = pair_device(client, app)
    keyboard_component = next(
        component
        for profile in app.state.runtime.store.config.profiles
        for workspace in profile.workspaces
        for component in workspace.components
        if component.type == "keyboard"
    )
    app.state.runtime.capabilities["clipboard"] = {"supported": True}

    async def capture_active_text() -> str:
        return "PC text"

    monkeypatch.setattr(app.state.runtime.actions, "capture_active_text", capture_active_text)

    with client.websocket_connect(f"/ws/mobile?session={paired['session_token']}") as websocket:
        websocket.receive_json()
        websocket.send_json(
            {
                "type": "keyboard_activate",
                "request_id": "keyboard_sync_reset",
                "session_id": "session_reset",
                "component_id": keyboard_component.id,
                "keyboard_sync_protocol": 2,
            }
        )
        assert websocket.receive_json()["type"] == "keyboard_value"
        app.state.runtime.input_backend.notify_activity("pointer")
        reset = websocket.receive_json()
        websocket.send_json(
            {
                "type": "keyboard_edit",
                "request_id": "keyboard_stale",
                "session_id": "session_reset",
                "component_id": keyboard_component.id,
                "delete_before": 0,
                "text": "stale",
            }
        )
        stale = websocket.receive_json()

    assert reset == {
        "type": "keyboard_reset",
        "session_id": "session_reset",
        "reason": "pointer",
    }
    assert stale["type"] == "keyboard_reset"
    assert stale["reason"] == "inactive"
    assert ("edit_text", 0, "stale") not in app.state.runtime.input_backend.events


def test_keyboard_permission_is_enforced(client: TestClient, app) -> None:
    paired = pair_device(client, app)
    keyboard_component = next(
        component
        for profile in app.state.runtime.store.config.profiles
        for workspace in profile.workspaces
        for component in workspace.components
        if component.type == "keyboard"
    )

    def remove_permission(config) -> None:
        device = config.find_device(paired["device_id"])
        device.permissions = [
            permission
            for permission in device.permissions
            if permission != Permission.INPUT_KEYBOARD
        ]

    app.state.runtime.store.mutate(remove_permission)
    with client.websocket_connect(f"/ws/mobile?session={paired['session_token']}") as websocket:
        websocket.receive_json()
        websocket.send_json(
            {
                "type": "keyboard_edit",
                "request_id": "keyboard_denied",
                "component_id": keyboard_component.id,
                "delete_before": 0,
                "text": "blocked",
            }
        )
        message = websocket.receive_json()

    assert message["type"] == "error"
    assert "権限" in message["message"]
    assert ("edit_text", 0, "blocked") not in app.state.runtime.input_backend.events


def test_keyboard_clipboard_write_permission_is_enforced(client: TestClient, app) -> None:
    paired = pair_device(client, app)
    keyboard_component = next(
        component
        for profile in app.state.runtime.store.config.profiles
        for workspace in profile.workspaces
        for component in workspace.components
        if component.type == "keyboard"
    )

    def remove_permission(config) -> None:
        device = config.find_device(paired["device_id"])
        device.permissions = [
            permission
            for permission in device.permissions
            if permission != Permission.CLIPBOARD_WRITE
        ]

    app.state.runtime.store.mutate(remove_permission)
    with client.websocket_connect(f"/ws/mobile?session={paired['session_token']}") as websocket:
        websocket.receive_json()
        websocket.send_json(
            {
                "type": "keyboard_activate",
                "request_id": "keyboard_sync_without_write",
                "session_id": "session_without_write",
                "component_id": keyboard_component.id,
            }
        )
        message = websocket.receive_json()

    assert message["type"] == "error"
    assert "書込権限" in message["message"]


def test_malformed_pointer_values_do_not_disconnect_mobile(client: TestClient, app) -> None:
    paired = pair_device(client, app)
    backend = app.state.runtime.input_backend

    with client.websocket_connect(f"/ws/mobile?session={paired['session_token']}") as websocket:
        websocket.receive_json()
        websocket.send_json(
            {
                "type": "pointer_move",
                "dx": "not-a-number",
                "dy": None,
                "sensitivity": "invalid",
                "acceleration": float("inf"),
            }
        )
        websocket.send_json({"type": "heartbeat"})
        assert websocket.receive_json()["type"] == "heartbeat"

    assert ("move", 0.0, 0.0) in backend.events


def test_joystick_can_drive_the_shared_pointer_backend(client: TestClient, app) -> None:
    paired = pair_device(client, app)
    backend = app.state.runtime.input_backend
    component_id = ""

    def configure_joystick(config) -> None:
        nonlocal component_id
        for profile in config.profiles:
            for workspace in profile.workspaces:
                for component in workspace.components:
                    if component.type == "joystick":
                        component_id = component.id
                        component.config.update(
                            {
                                "output": "pointer",
                                "rate_hz": 30,
                                "pointer_speed": 600,
                                "pointer_curve": 1,
                            }
                        )
                        return

    app.state.runtime.store.mutate(configure_joystick)
    assert component_id
    with client.websocket_connect(f"/ws/mobile?session={paired['session_token']}") as websocket:
        websocket.receive_json()
        websocket.send_json(
            {
                "type": "joystick",
                "component_id": component_id,
                "payload": {"x": 0.5, "y": 0.25},
            }
        )
        websocket.send_json({"type": "heartbeat"})
        assert websocket.receive_json()["type"] == "heartbeat"

    assert ("move", 10.0, -5.0) in backend.events


def test_action_permission_is_enforced(client: TestClient, app) -> None:
    paired = pair_device(client, app)

    def remove_permission(config) -> None:
        device = config.find_device(paired["device_id"])
        device.permissions = [permission for permission in device.permissions if permission != Permission.ACTION_EXECUTE]

    app.state.runtime.store.mutate(remove_permission)
    with client.websocket_connect(f"/ws/mobile?session={paired['session_token']}") as websocket:
        websocket.receive_json()
        websocket.send_json({"type": "action", "request_id": "r2", "preset_id": "action_media"})
        message = websocket.receive_json()
        assert message["type"] == "error"
        assert "権限" in message["message"]


def test_only_one_distinct_device_can_be_active(client: TestClient, app) -> None:
    first = pair_device(client, app, name="first")
    second = pair_device(client, app, name="second")
    with client.websocket_connect(f"/ws/mobile?session={first['session_token']}") as first_socket:
        first_socket.receive_json()
        with client.websocket_connect(f"/ws/mobile?session={second['session_token']}") as second_socket:
            assert second_socket.receive_json()["type"] == "busy"
            try:
                second_socket.receive_json()
            except WebSocketDisconnect as exc:
                assert exc.code == 4409
        first_socket.send_json({"type": "heartbeat"})
        assert first_socket.receive_json()["type"] == "heartbeat"
