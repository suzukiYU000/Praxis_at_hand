from __future__ import annotations

import argparse
import asyncio
import json
import socket
import tempfile
from pathlib import Path
from typing import Any
from urllib.request import Request, urlopen

import uvicorn
import websockets

from .app import ADMIN_TOKEN_HEADER, create_app
from .input_backend import MockInputBackend


def _http_json(
    url: str,
    *,
    payload: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    request = Request(
        url,
        data=data,
        method="POST" if payload is not None else "GET",
        headers={
            **({"Content-Type": "application/json"} if payload is not None else {}),
            **(headers or {}),
        },
    )
    with urlopen(request, timeout=10) as response:
        return json.loads(response.read().decode("utf-8"))


async def simulate_mobile_signals() -> dict[str, Any]:
    """Exercise pairing, WebSocket input, and an action over a real loopback socket."""
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(("127.0.0.1", 0))
    listener.listen(128)
    listener.setblocking(False)
    port = listener.getsockname()[1]

    with tempfile.TemporaryDirectory(prefix="praxis-mobile-smoke-") as directory:
        app = create_app(
            data_dir=Path(directory),
            advertise_host="127.0.0.1",
            bind_host="127.0.0.1",
            port=port,
            mock_input=True,
            testing=True,
            enable_mdns=False,
        )
        runtime = app.state.runtime
        backend = runtime.input_backend
        if not isinstance(backend, MockInputBackend):
            raise RuntimeError("擬似信号試験でモック入力バックエンドを開始できませんでした。")
        runtime.capabilities["clipboard"] = {"supported": True}

        async def simulated_active_text() -> str:
            return ""

        async def simulated_edit_active_text(delete_before: int, text: str) -> None:
            backend.edit_text(delete_before, text)

        runtime.actions.capture_active_text = simulated_active_text  # type: ignore[method-assign,union-attr]
        runtime.actions.edit_active_text = simulated_edit_active_text  # type: ignore[method-assign,union-attr]

        server = uvicorn.Server(
            uvicorn.Config(
                app,
                host="127.0.0.1",
                port=port,
                log_level="warning",
                access_log=False,
            )
        )
        server_task = asyncio.create_task(server.serve(sockets=[listener]))
        try:
            for _ in range(200):
                if server.started:
                    break
                if server_task.done():
                    await server_task
                await asyncio.sleep(0.01)
            else:
                raise TimeoutError("擬似信号試験用サーバーの起動がタイムアウトしました。")

            base_url = f"http://127.0.0.1:{port}"
            token = runtime.pair_tokens.issue(60)
            paired = await asyncio.to_thread(
                _http_json,
                f"{base_url}/api/pair",
                payload={
                    "pair_token": token.value,
                    "device_name": "Simulated smartphone",
                    "platform": "praxis-smoke",
                    "user_agent": "Praxis mobile signal simulator",
                },
            )

            websocket_url = (
                f"ws://127.0.0.1:{port}/ws/mobile?session={paired['session_token']}"
            )
            async with websockets.connect(websocket_url, origin=base_url) as websocket:
                bootstrap = json.loads(await websocket.recv())
                if bootstrap.get("type") != "bootstrap":
                    raise AssertionError("WebSocketの初期応答がbootstrapではありません。")
                keyboard_component_id = next(
                    component["id"]
                    for profile in bootstrap["payload"]["profiles"]
                    for workspace in profile["workspaces"]
                    for component in workspace["components"]
                    if component["type"] == "keyboard"
                )

                await websocket.send(
                    json.dumps(
                        {
                            "type": "pointer_move",
                            "dx": 12,
                            "dy": -4,
                            "sensitivity": 1,
                            "acceleration": 0,
                        }
                    )
                )
                await websocket.send(json.dumps({"type": "pointer_down", "button": "left"}))
                await websocket.send(json.dumps({"type": "pointer_up", "button": "left"}))
                await websocket.send(json.dumps({"type": "pointer_click", "button": "right"}))
                await websocket.send(json.dumps({"type": "scroll", "dx": 0, "dy": -3}))
                await websocket.send(
                    json.dumps(
                        {
                            "type": "keyboard_activate",
                            "request_id": "smoke-keyboard-sync",
                            "session_id": "smoke-keyboard-session",
                            "component_id": keyboard_component_id,
                            "keyboard_sync_protocol": 2,
                        }
                    )
                )
                keyboard_value = json.loads(await websocket.recv())
                if keyboard_value.get("type") != "keyboard_value":
                    raise AssertionError("PC入力欄の同期結果が返りませんでした。")
                await websocket.send(
                    json.dumps(
                        {
                            "type": "keyboard_edit",
                            "request_id": "smoke-keyboard",
                            "session_id": "smoke-keyboard-session",
                            "component_id": keyboard_component_id,
                            "base_state_version": 0,
                            "state_version": 1,
                            "delete_before": 0,
                            "text": "Praxis",
                            "retained_text": "",
                            "removed_text": "",
                        }
                    )
                )
                keyboard_applied = json.loads(await websocket.recv())
                if keyboard_applied.get("type") != "keyboard_edit_applied":
                    raise AssertionError("キーボード入力の適用確認が返りませんでした。")
                await websocket.send(
                    json.dumps(
                        {
                            "type": "action",
                            "request_id": "smoke-action",
                            "preset_id": "action_rotate_next",
                        }
                    )
                )
                action_result = json.loads(await websocket.recv())
                if action_result.get("type") != "action_result":
                    raise AssertionError("アクション結果が返りませんでした。")
                if action_result.get("result", {}).get("status") != "ok":
                    raise AssertionError(f"アクションが成功しませんでした: {action_result!r}")

                state = await asyncio.to_thread(
                    _http_json,
                    f"{base_url}/api/admin/state",
                    headers={ADMIN_TOKEN_HEADER: runtime.admin_token},
                )
                active_connection = state["server"]["active_connection"]
                if not active_connection:
                    raise AssertionError("管理画面の接続状態に擬似スマホが反映されませんでした。")

            event_names = [event[0] for event in backend.events]
            required_events = {"move", "down", "up", "click", "scroll", "hotkey", "edit_text"}
            missing = sorted(required_events - set(event_names))
            if missing:
                raise AssertionError(f"発火しなかった入力イベント: {', '.join(missing)}")
            if ("move", 12.0, -4.0) not in backend.events:
                raise AssertionError("ポインター移動値が入力バックエンドへ届きませんでした。")
            if ("click", "right") not in backend.events:
                raise AssertionError("右クリックが入力バックエンドへ届きませんでした。")
            if ("edit_text", 0, "Praxis") not in backend.events:
                raise AssertionError("キーボード入力が入力バックエンドへ届きませんでした。")

            return {
                "status": "ok",
                "paired_device": "Simulated smartphone",
                "transport": "HTTP + WebSocket over 127.0.0.1",
                "verified": [
                    "pairing",
                    "websocket bootstrap",
                    "pointer move",
                    "button down/up",
                    "right click",
                    "scroll",
                    "native keyboard text",
                    "registered action",
                    "admin active connection",
                ],
                "backend_events": [list(event) for event in backend.events],
            }
        finally:
            server.should_exit = True
            await server_task
            listener.close()


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="実PCを操作せず、擬似スマホ信号でPraxisの発火経路を検証します。"
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="結果をJSONだけで表示します。",
    )
    args = parser.parse_args(argv)
    result = asyncio.run(simulate_mobile_signals())
    if args.json:
        print(json.dumps(result, ensure_ascii=False))
        return
    print("Praxis 擬似スマホ信号試験: PASS")
    for item in result["verified"]:
        print(f"  - {item}")


if __name__ == "__main__":
    main()
