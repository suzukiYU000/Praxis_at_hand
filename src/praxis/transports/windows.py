from __future__ import annotations

import asyncio
import contextlib
import json
import os
import secrets
import shutil
import socket
import struct
import subprocess
import sys
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .bluetooth import (
    BluetoothServiceStatus,
    IncomingConnectionHandler,
    IncomingRfcommConnection,
)

BRIDGE_HEADER_SIZE = 4
BRIDGE_METADATA_LIMIT = 8 * 1024
BRIDGE_METADATA_TIMEOUT_SECONDS = 5.0
HELPER_READY_TIMEOUT_SECONDS = 15.0
HELPER_NAME = "Praxis.WindowsBluetooth.exe"

ProcessFactory = Callable[..., Awaitable[asyncio.subprocess.Process]]


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _repository_root() -> Path:
    return Path(__file__).resolve().parents[3]


def find_windows_bluetooth_helper(explicit: Path | None = None) -> Path | None:
    """Find the native helper in a source checkout or a frozen distribution."""

    candidates: list[Path] = []
    if explicit is not None:
        candidates.append(explicit)
    configured = os.environ.get("PRAXIS_WINDOWS_BLUETOOTH_HELPER")
    if configured:
        candidates.append(Path(configured))
    if getattr(sys, "frozen", False):
        candidates.append(Path(sys.executable).resolve().parent / HELPER_NAME)
        bundle_root = getattr(sys, "_MEIPASS", None)
        if bundle_root:
            candidates.append(Path(bundle_root) / HELPER_NAME)
    candidates.extend(
        [
            _repository_root() / "build" / "windows-bluetooth" / "win-x64" / HELPER_NAME,
            _repository_root() / "build" / "windows-bluetooth" / "win-arm64" / HELPER_NAME,
        ]
    )
    discovered = shutil.which(HELPER_NAME) or shutil.which("Praxis.WindowsBluetooth")
    if discovered:
        candidates.append(Path(discovered))
    return next((path.resolve() for path in candidates if path.is_file()), None)


async def _receive_exactly(sock: socket.socket, size: int) -> bytes:
    loop = asyncio.get_running_loop()
    chunks = bytearray()
    while len(chunks) < size:
        chunk = await loop.sock_recv(sock, size - len(chunks))
        if not chunk:
            raise ConnectionError("Windows Bluetooth bridge closed before metadata was complete")
        chunks.extend(chunk)
    return bytes(chunks)


class WindowsRfcommService:
    """Publish RFCOMM through WinRT and bridge its raw stream into asyncio.

    The bundled .NET helper owns the Windows Runtime objects. Each accepted
    RFCOMM socket is copied to an authenticated, loopback-only TCP bridge. The
    Python side consumes a small metadata prelude and then hands the untouched
    byte stream to the transport-independent TLS session.
    """

    def __init__(
        self,
        service_uuid: str,
        on_connection: IncomingConnectionHandler,
        *,
        helper_path: Path | None = None,
        process_factory: ProcessFactory | None = None,
    ) -> None:
        self.service_uuid = service_uuid
        self.on_connection = on_connection
        self.status = BluetoothServiceStatus(service_uuid=service_uuid)
        self._helper_path = helper_path
        self._process_factory = process_factory or asyncio.create_subprocess_exec
        self._bridge_token = ""
        self._listener: socket.socket | None = None
        self._accept_task: asyncio.Task[None] | None = None
        self._process: asyncio.subprocess.Process | None = None
        self._process_tasks: set[asyncio.Task[None]] = set()
        self._connection_tasks: dict[str, asyncio.Task[None]] = {}
        self._sockets: dict[str, socket.socket] = {}
        self._stopping = False

    async def start(self) -> None:
        if self._process is not None:
            return
        self._stopping = False
        self.status.state = "starting"
        self.status.reason = "WindowsへRFCOMMサービスを登録しています。"
        helper = find_windows_bluetooth_helper(self._helper_path)
        if helper is None:
            self._mark_start_error(
                "Windows Bluetooth helperが見つかりません。配布物を展開し直してください。"
            )
            return
        try:
            self._open_listener()
            assert self._listener is not None
            bridge_port = int(self._listener.getsockname()[1])
            self._bridge_token = secrets.token_urlsafe(32)
            creationflags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
            helper_environment = os.environ.copy()
            helper_environment["PRAXIS_BRIDGE_TOKEN"] = self._bridge_token
            self._process = await self._process_factory(
                str(helper),
                "--service-uuid",
                self.service_uuid,
                "--bridge-host",
                "127.0.0.1",
                "--bridge-port",
                str(bridge_port),
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                creationflags=creationflags,
                env=helper_environment,
            )
            ready = await self._read_ready_event()
            self.status.adapter_name = str(ready.get("adapter_name") or "Windows Bluetooth")
            self.status.adapter_address = str(ready.get("adapter_address") or "")
            self.status.adapter_path = str(ready.get("adapter_id") or "windows://default")
            self.status.adapter_pairable = bool(ready.get("adapter_pairable", False))
            self.status.supported = True
            self.status.state = "listening"
            self.status.reason = (
                "AndroidからのBluetooth接続を待っています。"
                if self.status.adapter_pairable
                else "RFCOMM待受中です。新規端末はWindowsのBluetooth設定で先にペアリングしてください。"
            )
            self.status.last_error = ""
            self._accept_task = asyncio.create_task(
                self._accept_loop(), name="praxis-windows-rfcomm-bridge"
            )
            self._track_process_task(self._watch_stdout())
            self._track_process_task(self._watch_stderr())
            self._track_process_task(self._watch_process())
        except asyncio.CancelledError:
            await self.stop()
            raise
        except Exception as exc:
            await self._close_resources()
            self._mark_start_error(str(exc))

    async def stop(self) -> None:
        if self._stopping:
            return
        self._stopping = True
        self.status.state = "stopping"
        self.status.reason = "Bluetoothサービスを終了しています。"
        await self._close_resources()
        self.status.state = "stopped"
        self.status.supported = False
        self.status.reason = "Bluetoothサービスは停止しています。"
        self._stopping = False

    def _open_listener(self) -> None:
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind(("127.0.0.1", 0))
        listener.listen(4)
        listener.setblocking(False)
        self._listener = listener

    async def _read_ready_event(self) -> dict[str, Any]:
        process = self._process
        if process is None or process.stdout is None:
            raise RuntimeError("Windows Bluetooth helperの標準出力を開けません。")
        raw = await asyncio.wait_for(
            process.stdout.readline(), timeout=HELPER_READY_TIMEOUT_SECONDS
        )
        if not raw:
            detail = await self._read_startup_stderr()
            raise RuntimeError(detail or "Windows Bluetooth helperが起動前に終了しました。")
        try:
            event = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise RuntimeError("Windows Bluetooth helperの起動応答が不正です。") from exc
        if not isinstance(event, dict):
            raise RuntimeError("Windows Bluetooth helperの起動応答が不正です。")
        if event.get("type") == "error":
            raise RuntimeError(str(event.get("message") or "RFCOMMサービスを開始できません。"))
        if event.get("type") != "ready":
            raise RuntimeError("Windows Bluetooth helperからready応答がありません。")
        return event

    async def _read_startup_stderr(self) -> str:
        process = self._process
        if process is None or process.stderr is None:
            return ""
        with contextlib.suppress(asyncio.TimeoutError):
            raw = await asyncio.wait_for(process.stderr.readline(), timeout=0.2)
            return raw.decode("utf-8", errors="replace").strip()
        return ""

    async def _accept_loop(self) -> None:
        listener = self._listener
        if listener is None:
            return
        loop = asyncio.get_running_loop()
        try:
            while not self._stopping:
                bridge_socket, address = await loop.sock_accept(listener)
                bridge_socket.setblocking(False)
                if address[0] != "127.0.0.1":
                    bridge_socket.close()
                    continue
                task = asyncio.create_task(
                    self._run_bridge_connection(bridge_socket, address),
                    name="praxis-windows-rfcomm-client",
                )
                self._process_tasks.add(task)
                task.add_done_callback(self._process_tasks.discard)
        except asyncio.CancelledError:
            raise
        except OSError as exc:
            if not self._stopping:
                self.status.last_error = str(exc)
                self.status.state = "error"
                self.status.reason = "Windows Bluetooth bridgeの待受が停止しました。"

    async def _run_bridge_connection(
        self,
        bridge_socket: socket.socket,
        address: tuple[str, int],
    ) -> None:
        connection_key = ""
        try:
            metadata = await asyncio.wait_for(
                self._read_bridge_metadata(bridge_socket),
                timeout=BRIDGE_METADATA_TIMEOUT_SECONDS,
            )
            supplied_token = metadata.pop("token", "")
            if not isinstance(supplied_token, str) or not secrets.compare_digest(
                supplied_token, self._bridge_token
            ):
                raise PermissionError("Windows Bluetooth bridge tokenが一致しません。")
            connection_id = _bounded_metadata_text(metadata.get("connection_id"), 160)
            remote_address = _bounded_metadata_text(metadata.get("remote_address"), 64)
            remote_name = _bounded_metadata_text(metadata.get("remote_name"), 256)
            connection_key = remote_address or connection_id or f"bridge-{address[1]}"
            self._disconnect_connection(connection_key)
            self._sockets[connection_key] = bridge_socket
            current_task = asyncio.current_task()
            if current_task is not None:
                self._connection_tasks[connection_key] = current_task
            self.status.active_connections = len(self._sockets)
            self.status.accepted_connections += 1
            self.status.last_device_path = f"windows://rfcomm/{connection_id or connection_key}"
            self.status.last_connected_at = _utc_now_iso()
            self.status.state = "connected"
            self.status.reason = "Bluetooth無線経路へ接続されました。TLS認証を開始しています。"
            incoming = IncomingRfcommConnection(
                device_path=self.status.last_device_path,
                socket=bridge_socket,
                properties={
                    "remote_address": remote_address,
                    "remote_name": remote_name,
                    "bridge_peer": f"{address[0]}:{address[1]}",
                },
            )
            await self.on_connection(incoming)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self.status.last_error = str(exc)
        finally:
            if connection_key and self._sockets.get(connection_key) is bridge_socket:
                self._sockets.pop(connection_key, None)
            if (
                connection_key
                and self._connection_tasks.get(connection_key) is asyncio.current_task()
            ):
                self._connection_tasks.pop(connection_key, None)
            with contextlib.suppress(OSError):
                bridge_socket.close()
            self.status.active_connections = len(self._sockets)
            if not self._stopping and self.status.supported and not self._sockets:
                self.status.state = "listening"
                self.status.reason = (
                    "RFCOMM待受中です。新規端末はWindowsのBluetooth設定で先にペアリングしてください。"
                )

    async def _read_bridge_metadata(self, bridge_socket: socket.socket) -> dict[str, Any]:
        header = await _receive_exactly(bridge_socket, BRIDGE_HEADER_SIZE)
        (size,) = struct.unpack(">I", header)
        if size <= 0 or size > BRIDGE_METADATA_LIMIT:
            raise ValueError("Windows Bluetooth bridge metadataの長さが不正です。")
        raw = await _receive_exactly(bridge_socket, size)
        try:
            metadata = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("Windows Bluetooth bridge metadataが不正です。") from exc
        if not isinstance(metadata, dict):
            raise ValueError("Windows Bluetooth bridge metadataがobjectではありません。")
        return metadata

    def _disconnect_connection(self, connection_key: str) -> None:
        existing_socket = self._sockets.pop(connection_key, None)
        if existing_socket is not None:
            with contextlib.suppress(OSError):
                existing_socket.close()
        existing_task = self._connection_tasks.pop(connection_key, None)
        if existing_task is not None and existing_task is not asyncio.current_task():
            existing_task.cancel()

    def _track_process_task(self, coroutine: Awaitable[None]) -> None:
        task = asyncio.create_task(coroutine)
        self._process_tasks.add(task)
        task.add_done_callback(self._process_tasks.discard)

    async def _watch_stdout(self) -> None:
        process = self._process
        if process is None or process.stdout is None:
            return
        while raw := await process.stdout.readline():
            try:
                event = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                continue
            if isinstance(event, dict) and event.get("type") == "connection_error":
                self.status.last_error = str(event.get("message") or "")

    async def _watch_stderr(self) -> None:
        process = self._process
        if process is None or process.stderr is None:
            return
        while raw := await process.stderr.readline():
            detail = raw.decode("utf-8", errors="replace").strip()
            if detail:
                self.status.last_error = detail[:1000]

    async def _watch_process(self) -> None:
        process = self._process
        if process is None:
            return
        return_code = await process.wait()
        if not self._stopping and self._process is process:
            self.status.supported = False
            self.status.state = "error"
            self.status.reason = "Windows Bluetooth helperが予期せず終了しました。"
            self.status.last_error = f"helper exit code: {return_code}"
            self._close_listener()
            for connection_key in list(self._sockets):
                self._disconnect_connection(connection_key)

    async def _close_resources(self) -> None:
        self._close_listener()
        accept_task = self._accept_task
        self._accept_task = None
        if accept_task is not None:
            accept_task.cancel()
            await asyncio.gather(accept_task, return_exceptions=True)
        for connection_key in list(self._sockets):
            self._disconnect_connection(connection_key)
        self.status.active_connections = 0

        process = self._process
        self._process = None
        if process is not None and process.returncode is None:
            if process.stdin is not None:
                with contextlib.suppress(Exception):
                    process.stdin.write(b"stop\n")
                    await process.stdin.drain()
            try:
                await asyncio.wait_for(process.wait(), timeout=3)
            except asyncio.TimeoutError:
                process.terminate()
                with contextlib.suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(process.wait(), timeout=3)
                if process.returncode is None:
                    process.kill()
                    await process.wait()

        process_tasks = [task for task in self._process_tasks if task is not asyncio.current_task()]
        for task in process_tasks:
            task.cancel()
        if process_tasks:
            await asyncio.gather(*process_tasks, return_exceptions=True)
        self._process_tasks.clear()
        self._bridge_token = ""

    def _close_listener(self) -> None:
        listener = self._listener
        self._listener = None
        if listener is not None:
            with contextlib.suppress(OSError):
                listener.close()

    def _mark_start_error(self, detail: str) -> None:
        self.status.state = "error"
        self.status.supported = False
        self.status.reason = f"Bluetoothサービスを開始できません: {detail}"
        self.status.last_error = detail


def _bounded_metadata_text(value: Any, maximum: int) -> str:
    if not isinstance(value, str):
        return ""
    return value.strip()[:maximum]
