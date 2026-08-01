from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

from conftest import pair_device
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from praxis.models import Permission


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
