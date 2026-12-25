from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import json
import math
import os
import platform
import re
import secrets
import subprocess
import sys
import time
from collections.abc import Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from html import escape
from pathlib import Path
from typing import Any, BinaryIO, Literal
from urllib.parse import quote, urlparse

import qrcode
from fastapi import (
    Depends,
    FastAPI,
    File,
    Header,
    HTTPException,
    Request,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
    status,
)
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.middleware.gzip import GZipMiddleware

from . import __version__, shortcuts
from .actions import ActionRunner
from .application_icons import application_icon
from .applications import discover_applications
from .bluetooth_files import BluetoothFileTransferSession, remove_stale_bluetooth_uploads
from .capabilities import detect_capabilities
from .catalog import ACTION_CATALOG, CATALOG_BY_TYPE
from .config_store import ConfigStore
from .connection_mode import DEFAULT_CONNECTION_MODE, ConnectionMode
from .connections import ConnectionLease, PeerConnectionRegistry
from .input_backend import InputBackend, MockInputBackend, PynputInputBackend
from .local_assets import asset_payload, ensure_local_asset_directories, resolve_icon
from .mdns import MdnsAdvertiser, MdnsStatus
from .models import (
    ActionPreset,
    AppConfig,
    Component,
    ComponentPlacement,
    Device,
    PairRequest,
    Permission,
    Profile,
    ResumeRequest,
    SessionResponse,
    Workspace,
    WorkspaceLayout,
    new_id,
    utc_now_iso,
)
from .native_diagnostics import measurement
from .network import (
    choose_advertise_host,
    discover_ipv4_addresses,
    pairing_ipv4_addresses,
)
from .platform_paths import PathOpenUnavailableError, open_path
from .portable_config import (
    MAX_ARCHIVE_BYTES,
    PortableConfigError,
    build_portable_archive,
    install_portable_assets,
    prepare_portable_import,
)
from .protocol import FrameKind, JsonMessageConnection, decode_control_message
from .security import (
    PairTokenManager,
    Session,
    SessionManager,
    hash_secret,
    path_is_within,
    verify_secret,
)
from .transports import (
    BluetoothService,
    BluetoothServiceStatus,
    IncomingRfcommConnection,
    create_bluetooth_service,
)
from .transports.bluetooth_session import (
    BluetoothJsonConnection,
    accept_bluetooth_connection,
    bounded_text,
    build_bluetooth_pairing_payload,
    send_bluetooth_error,
)
from .transports.secure_channel import HostIdentityError, HostTlsIdentity
from .transports.wifi import WifiService
from .watch_direct import INPUT as WATCH_INPUT
from .watch_direct import WatchGrants, WatchReplyCollector, decode_input, input_window
from .web_assets import STATIC_DIR, TEMPLATE_DIR

PROJECT_DIR = Path(__file__).resolve().parents[2]
SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._()\-\u3000-\u9fff]+")
RELOAD_RESUME_WINDOW = timedelta(hours=1)
PAIRING_QR_TTL_SECONDS = 600
PUBLIC_WIFI_QR_TTL_SECONDS = 90
PUBLIC_WIFI_MARKER = "public-wifi"
PAIRING_SCAN_GRACE_SECONDS = 600
ADMIN_TOKEN_HEADER = "X-Praxis-Admin-Token"
KEYBOARD_DESKTOP_SYNC_DEBOUNCE_SECONDS = 0.18
KEYBOARD_CAPTURE_TIMEOUT_SECONDS = 4.0
KEYBOARD_SYNC_PROTOCOL_VERSION = 2
BUILD_ID_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+\-]{0,79}")
LifecycleAction = Literal["restart", "shutdown"]
LifecycleHandler = Callable[[LifecycleAction], None]


def _source_content_digest(project_dir: Path) -> str:
    digest = hashlib.sha256()
    candidates = [project_dir / "pyproject.toml", project_dir / "uv.lock"]
    package_dir = project_dir / "src" / "praxis"
    if not package_dir.is_dir():
        package_dir = Path(__file__).parent
    candidates.extend(
        path
        for path in sorted(package_dir.rglob("*"))
        if path.is_file() and path.suffix.lower() in {".py", ".css", ".html", ".js", ".json"}
    )
    web_dir = project_dir / "apps" / "web"
    if web_dir.is_dir():
        candidates.extend(path for path in sorted(web_dir.rglob("*")) if path.is_file())
    for path in candidates:
        if not path.is_file():
            continue
        try:
            relative = path.relative_to(project_dir)
        except ValueError:
            relative = path.relative_to(package_dir)
        try:
            digest.update(str(relative).encode("utf-8"))
            digest.update(b"\0")
            digest.update(path.read_bytes())
            digest.update(b"\0")
        except OSError:
            continue
    return digest.hexdigest()


def build_identifier(
    project_dir: Path = PROJECT_DIR,
    *,
    packaged_build_id_file: Path | None = None,
) -> str:
    override = os.environ.get("PRAXIS_BUILD_ID", "").strip()
    if override:
        return override[:80]
    build_id_file = packaged_build_id_file or Path(__file__).with_name("build-id.txt")
    try:
        packaged_build_id = build_id_file.read_text(encoding="ascii").strip()
    except OSError:
        packaged_build_id = ""
    if BUILD_ID_PATTERN.fullmatch(packaged_build_id):
        return packaged_build_id
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--short=12", "HEAD"],
            cwd=project_dir,
            check=True,
            capture_output=True,
            text=True,
            timeout=1,
        )
        revision = result.stdout.strip()
        if revision:
            dirty = subprocess.run(
                [
                    "git",
                    "status",
                    "--porcelain",
                    "--untracked-files=normal",
                    "--",
                    "src/praxis",
                    "pyproject.toml",
                ],
                cwd=project_dir,
                check=False,
                capture_output=True,
                text=True,
                timeout=1,
            )
            if dirty.stdout.strip():
                return f"{revision}+{_source_content_digest(project_dir)[:8]}"
            return revision
    except (OSError, subprocess.SubprocessError):
        pass
    return _source_content_digest(project_dir)[:12] or "unknown"


@dataclass
class Runtime:
    store: ConfigStore
    project_dir: Path
    advertise_host: str
    port: int
    scheme: str
    bind_host: str = "0.0.0.0"
    testing: bool = False
    connection_mode: ConnectionMode = "both"
    wifi_service: WifiService | None = None
    public_wifi: bool = False
    public_wifi_locked: bool = False
    mock_input: bool = False
    admin_token: str = field(default_factory=lambda: secrets.token_urlsafe(32))
    pair_tokens: PairTokenManager = field(
        default_factory=lambda: PairTokenManager(PAIRING_SCAN_GRACE_SECONDS)
    )
    bluetooth_pair_tokens: PairTokenManager = field(default_factory=PairTokenManager)
    sessions: SessionManager = field(default_factory=SessionManager)
    display_sessions: SessionManager = field(default_factory=SessionManager)
    display_enabled: bool = True
    file_transfer_enabled: bool = True
    route_probes: SessionManager = field(default_factory=SessionManager)
    native_metrics: dict[str, Any] = field(default_factory=dict)
    watch_grants: WatchGrants = field(default_factory=WatchGrants)
    display_stream: Any = None
    display_feedback: dict[str, Any] | None = None
    capabilities: dict[str, dict[str, Any]] = field(default_factory=dict)
    input_backend: InputBackend | None = None
    actions: ActionRunner | None = None
    connections: PeerConnectionRegistry = field(default_factory=PeerConnectionRegistry)
    pending_haptic_tests: dict[str, asyncio.Future[dict[str, Any]]] = field(default_factory=dict)
    stream_last_seen: dict[tuple[str, str], float] = field(default_factory=dict)
    latest_stream_state: dict[str, Any] = field(default_factory=dict)
    mdns_advertiser: MdnsAdvertiser | None = None
    mdns_status: MdnsStatus | None = None
    applications: list[dict[str, str]] = field(default_factory=list)
    shortcut_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    version: str = __version__
    build_id: str = "unknown"
    instance_id: str = field(default_factory=lambda: secrets.token_urlsafe(12))
    lifecycle_handler: LifecycleHandler | None = None
    lifecycle_action: LifecycleAction | None = None
    event_loop: asyncio.AbstractEventLoop | None = None
    active_keyboard_session_id: str | None = None
    active_keyboard_component_id: str | None = None
    active_keyboard_state_version: int = 0
    active_keyboard_value: str | None = None
    active_keyboard_protocol: int = KEYBOARD_SYNC_PROTOCOL_VERSION
    keyboard_refresh_task: asyncio.Task[None] | None = None
    bluetooth_service: BluetoothService | None = None
    bluetooth_status: BluetoothServiceStatus = field(default_factory=BluetoothServiceStatus)
    bluetooth_identity: HostTlsIdentity | None = None

    @property
    def active_device_id(self) -> str | None:
        return self.connections.device_id

    @property
    def active_socket(self) -> JsonMessageConnection | None:
        return self.connections.connection

    @property
    def active_connection(self) -> dict[str, Any] | None:
        return self.connections.metadata

    @property
    def stable_host(self) -> str:
        return f"{self.store.config.server.local_hostname}.local"

    @property
    def base_url(self) -> str:
        return f"{self.scheme}://{self.advertise_host}:{self.port}"

    @property
    def preferred_advertise_host(self) -> str:
        preferred = self.store.config.server.preferred_advertise_host or self.advertise_host
        routes = pairing_ipv4_addresses(discover_ipv4_addresses())
        available = {item.address for item in routes}
        if self.mdns_status and self.mdns_status.supported:
            available.add(self.mdns_status.hostname)
        if preferred in available:
            return preferred
        if self.advertise_host in available:
            return self.advertise_host
        return routes[0].address if routes else self.advertise_host

    @property
    def pairing_base_url(self) -> str:
        return f"{self.scheme}://{self.preferred_advertise_host}:{self.port}"

    async def disconnect_active(
        self, code: int = 4000, reason: str = "Disconnected by PC"
    ) -> None:
        detached = await self.connections.detach()
        socket = detached.connection if detached else None
        self.active_keyboard_session_id = None
        self.active_keyboard_component_id = None
        self.active_keyboard_state_version = 0
        self.active_keyboard_value = None
        self.active_keyboard_protocol = KEYBOARD_SYNC_PROTOCOL_VERSION
        refresh_task = self.keyboard_refresh_task
        self.keyboard_refresh_task = None
        if refresh_task:
            refresh_task.cancel()
        if self.actions:
            self.actions.cancel_active_text_edit()
        if self.input_backend:
            self.input_backend.release_all()
        if socket:
            try:
                await socket.close(code=code, reason=reason)
            except Exception:
                pass


async def _handle_bluetooth_client(
    runtime: Runtime,
    incoming: IncomingRfcommConnection,
) -> None:
    identity = runtime.bluetooth_identity
    if identity is None:
        raise RuntimeError("Bluetooth TLS identity unavailable.")
    secure: BluetoothJsonConnection | None = None
    claim = None
    try:
        secure, hello = await accept_bluetooth_connection(
            incoming,
            identity=identity,
            host_id=runtime.store.config.server.local_hostname,
        )
        runtime.bluetooth_status.secured_connections += 1
        runtime.bluetooth_status.last_tls_version = hello.tls_version
        runtime.bluetooth_status.last_error = ""
        authentication = await asyncio.wait_for(secure.receive_json(), timeout=10)
        kind = authentication.get("type")
        new_secret: str | None = None
        if kind == "pair":
            if runtime.connections.device_id is not None:
                await send_bluetooth_error(
                    secure,
                    "busy",
                    "Another device is connected. Disconnect it on the PC and try again.",
                )
                return
            pair_token = bounded_text(
                authentication.get("pair_token"),
                field="pair_token",
                maximum=512,
            )
            if not runtime.bluetooth_pair_tokens.consume(pair_token):
                await send_bluetooth_error(
                    secure,
                    "pair_token",
                    "Code expired or invalid. Scan a new code.",
                )
                return
            device, new_secret = _new_device_registration(
                runtime,
                name=hello.client_name,
                platform="android-native",
                user_agent=f"Praxis Android/{hello.client_version}",
                persist=False,
            )
            device.native_wifi_registration = incoming.properties.get("transport") == "wifi"
        elif kind == "resume":
            device_id = bounded_text(
                authentication.get("device_id"), field="device_id", maximum=120
            )
            device_secret = bounded_text(
                authentication.get("device_secret"),
                field="device_secret",
                maximum=512,
            )
            device = runtime.store.config.find_device(device_id)
            if (
                device is None
                or not device.enabled
                or (runtime.public_wifi and not device.native_wifi_registration)
                or not verify_secret(device_secret, device.secret_hash)
            ):
                await send_bluetooth_error(
                    secure,
                    "device_credentials",
                    "Pair again. On your PC, choose Show QR code.",
                )
                return
        else:
            await send_bluetooth_error(
                secure,
                "authentication_required",
                "Pair or reconnect to continue.",
            )
            return

        metadata = {
            "kind": incoming.properties.get("transport", "bluetooth"),
            "interface": incoming.properties.get("interface", runtime.bluetooth_status.adapter_name),
            "local_address": incoming.properties.get("local_address", runtime.bluetooth_status.adapter_address),
            "client_address": str(
                incoming.properties.get("remote_address")
                or incoming.device_path.rsplit("/dev_", 1)[-1].replace("_", ":")
            ),
            "tls_version": hello.tls_version,
        }
        claim = await runtime.connections.claim(device.id, secure, metadata)
        if claim is None:
            await send_bluetooth_error(
                secure,
                "busy",
                "Another device is connected. Disconnect it on the PC and try again.",
            )
            return
        if new_secret is not None:
            runtime.store.mutate(lambda config: config.devices.append(device))
        else:
            _mark_device_seen(runtime, device.id)
        await _activate_connection(runtime, claim.replaced, secure)
        response: dict[str, Any] = {
            "type": "paired" if new_secret is not None else "authenticated",
            "device_id": device.id,
            "bootstrap": build_mobile_payload(runtime, device),
        }
        if new_secret is not None:
            response["device_secret"] = new_secret
        await secure.send_json(response)
        runtime.bluetooth_status.authenticated_connections += 1
        runtime.bluetooth_status.last_disconnect_reason = ""
        runtime.bluetooth_status.reason = (
            f"{device.name} · {hello.tls_version} verified"
        )

        await _serve_bluetooth_messages(runtime, secure, claim.lease)
    except EOFError:
        pass
    finally:
        if claim is not None:
            await _release_connection(runtime, claim.lease)
        if secure is not None:
            await secure.close()


BLUETOOTH_PENDING_MESSAGE_LIMIT = 32
BLUETOOTH_HEARTBEAT_TIMEOUT_SECONDS = 2.0
BLUETOOTH_WATCHDOG_INTERVAL_SECONDS = 0.05
BLUETOOTH_PRIORITY_MESSAGES = {
    "heartbeat",
    "diagnostic_echo",
    "bootstrap_request",
    "profile_select",
    "pointer_move",
    "pointer_click",
    "pointer_down",
    "pointer_up",
    "scroll",
    "zoom",
    "joystick",
    "sensor",
}


async def _serve_bluetooth_messages(
    runtime: Runtime,
    connection: BluetoothJsonConnection,
    lease: ConnectionLease,
) -> None:
    """Reply to heartbeats while dispatching application messages in wire order.

    Only heartbeats bypass the dispatcher. Do not spawn an unbounded task per
    command, reorder input, or replay buffered commands after disconnection.
    A running handler retains its existing lifetime; watchdog expiry releases
    held input and closes the connection but cannot cancel an OS command that
    has already started in a worker thread.
    """
    messages: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue(
        maxsize=BLUETOOTH_PENDING_MESSAGE_LIMIT
    )
    reader_finished = False
    last_message_at = asyncio.get_running_loop().time()

    def permitted(permission: Permission) -> bool:
        device = runtime.store.config.find_device(lease.device_id)
        return bool(device and device.enabled and permission in device.permissions)

    transfers = BluetoothFileTransferSession(
        directory=_transfer_directory(runtime),
        maximum_upload_bytes=runtime.store.config.server.max_upload_mb * 1024 * 1024,
        send_json=connection.send_json,
        send_blob=connection.send_blob,
        allow_upload=lambda: permitted(Permission.FILE_UPLOAD),
        allow_download=lambda: permitted(Permission.FILE_DOWNLOAD),
    )

    async def read_messages() -> None:
        nonlocal reader_finished, last_message_at
        try:
            while runtime.active_socket is connection:
                frame = await connection.receive_frame()
                if runtime.active_socket is not connection:
                    return
                last_message_at = asyncio.get_running_loop().time()
                runtime.bluetooth_status.received_messages += 1
                runtime.bluetooth_status.last_message_at = utc_now_iso()
                if frame.kind is FrameKind.BLOB_CHUNK:
                    await transfers.handle_blob(frame.payload)
                    continue
                message = decode_control_message(frame)
                if await transfers.handle_control(message):
                    continue
                if message.get("type") in BLUETOOTH_PRIORITY_MESSAGES:
                    if await handle_mobile_message(runtime, connection, lease.device_id, message):
                        return
                else:
                    try:
                        messages.put_nowait(message)
                        runtime.bluetooth_status.max_pending_messages = max(
                            runtime.bluetooth_status.max_pending_messages,
                            messages.qsize(),
                        )
                    except asyncio.QueueFull:
                        await send_bluetooth_error(
                            connection,
                            "backpressure",
                            "Too many pending actions. Reconnect to continue.",
                        )
                        return
        finally:
            reader_finished = True
            if messages.empty():
                messages.put_nowait(None)

    async def watch_for_silence() -> None:
        while runtime.active_socket is connection:
            silent_for = asyncio.get_running_loop().time() - last_message_at
            if silent_for >= BLUETOOTH_HEARTBEAT_TIMEOUT_SECONDS:
                runtime.bluetooth_status.watchdog_disconnects += 1
                runtime.bluetooth_status.last_watchdog_at = utc_now_iso()
                runtime.bluetooth_status.last_disconnect_reason = "heartbeat_timeout"
                await _release_connection(runtime, lease)
                await connection.close(
                    code=4008,
                    reason="Bluetooth heartbeat timeout",
                )
                while not messages.empty():
                    messages.get_nowait()
                messages.put_nowait(None)
                return
            await asyncio.sleep(
                min(
                    BLUETOOTH_WATCHDOG_INTERVAL_SECONDS,
                    BLUETOOTH_HEARTBEAT_TIMEOUT_SECONDS - silent_for,
                )
            )

    reader = asyncio.create_task(read_messages(), name="bluetooth-receive")
    watchdog = asyncio.create_task(watch_for_silence(), name="bluetooth-watchdog")
    try:
        while not reader_finished and runtime.active_socket is connection:
            message = await messages.get()
            if reader_finished or message is None or runtime.active_socket is not connection:
                break
            if await handle_mobile_message(runtime, connection, lease.device_id, message):
                return
    finally:
        reader.cancel()
        watchdog.cancel()
        await asyncio.gather(reader, watchdog, return_exceptions=True)
        await transfers.close()


def _make_input_backend(mock: bool) -> InputBackend:
    if mock:
        return MockInputBackend()
    return PynputInputBackend()


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat()


def _within_reload_resume_window(device: Device) -> bool:
    try:
        last_authenticated = datetime.fromisoformat(device.last_seen_at)
        if last_authenticated.tzinfo is None:
            last_authenticated = last_authenticated.replace(tzinfo=timezone.utc)
        elapsed = datetime.now(timezone.utc) - last_authenticated.astimezone(timezone.utc)
    except (TypeError, ValueError):
        return False
    return timedelta(0) <= elapsed <= RELOAD_RESUME_WINDOW


def _new_device_registration(
    runtime: Runtime,
    *,
    name: str,
    platform: str,
    user_agent: str,
    persist: bool = True,
) -> tuple[Device, str]:
    device_secret = secrets.token_urlsafe(40)
    profile_ids = [profile.id for profile in runtime.store.config.profiles]
    device = Device(
        name=name.strip()[:80] or "Mobile device",
        platform=platform.strip()[:80],
        user_agent=user_agent[:500],
        secret_hash=hash_secret(device_secret),
        allowed_profile_ids=profile_ids,
        active_profile_id=profile_ids[0] if profile_ids else None,
    )
    if not runtime.file_transfer_enabled:
        device.permissions = [
            p for p in device.permissions if p not in (Permission.FILE_UPLOAD, Permission.FILE_DOWNLOAD)
        ]
    if persist:
        runtime.store.mutate(lambda config: config.devices.append(device))
    return device, device_secret


def _mark_device_seen(runtime: Runtime, device_id: str) -> None:
    def update(candidate: AppConfig) -> None:
        target = candidate.find_device(device_id)
        if target:
            target.last_seen_at = utc_now_iso()

    runtime.store.mutate(update)


async def _activate_connection(
    runtime: Runtime,
    replaced: JsonMessageConnection | None,
    current: JsonMessageConnection,
) -> None:
    runtime.active_keyboard_session_id = None
    runtime.active_keyboard_component_id = None
    runtime.active_keyboard_state_version = 0
    runtime.active_keyboard_value = None
    runtime.active_keyboard_protocol = KEYBOARD_SYNC_PROTOCOL_VERSION
    refresh_task = runtime.keyboard_refresh_task
    runtime.keyboard_refresh_task = None
    if refresh_task:
        refresh_task.cancel()
    runtime.actions.cancel_active_text_edit()  # type: ignore[union-attr]
    if replaced and replaced is not current:
        runtime.watch_grants.revoke_connection(replaced)
        runtime.input_backend.release_all()  # type: ignore[union-attr]
        try:
            await replaced.close(code=4001, reason="Reconnected")
        except Exception:
            pass


async def _release_connection(runtime: Runtime, lease: ConnectionLease) -> None:
    runtime.watch_grants.revoke_connection(lease.connection)
    cleared_keyboard = await runtime.connections.release(lease)
    if not cleared_keyboard:
        return
    runtime.active_keyboard_session_id = None
    runtime.active_keyboard_component_id = None
    runtime.active_keyboard_state_version = 0
    runtime.active_keyboard_value = None
    runtime.active_keyboard_protocol = KEYBOARD_SYNC_PROTOCOL_VERSION
    refresh_task = runtime.keyboard_refresh_task
    runtime.keyboard_refresh_task = None
    if refresh_task:
        refresh_task.cancel()
    runtime.actions.cancel_active_text_edit()  # type: ignore[union-attr]
    runtime.input_backend.release_all()  # type: ignore[union-attr]


def _bounded_float(value: Any, default: float, minimum: float, maximum: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    if not math.isfinite(number):
        return default
    return max(minimum, min(maximum, number))


def _move_pointer(
    runtime: Runtime,
    dx: float,
    dy: float,
    *,
    sensitivity: float = 1.0,
    acceleration: float = 0.15,
) -> None:
    magnitude = math.hypot(dx, dy)
    gain = sensitivity * (1.0 + acceleration * min(magnitude / 20.0, 3.0))
    runtime.input_backend.move_relative(dx * gain, dy * gain)  # type: ignore[union-attr]


def _client_is_loopback(request: Request, testing: bool) -> bool:
    host = request.client.host if request.client else ""
    if testing and host in {"testclient", "127.0.0.1", "::1"}:
        return True
    return host in {"127.0.0.1", "::1", "localhost"}


def _admin_host_is_allowed(request: Request, testing: bool) -> bool:
    requested_host = (urlparse(f"//{request.headers.get('host', '')}").hostname or "").lower()
    allowed = {"localhost", "127.0.0.1", "::1"}
    if testing:
        allowed.add("testserver")
    return requested_host.rstrip(".") in allowed


def _admin_origin_is_allowed(request: Request) -> bool:
    if request.headers.get("sec-fetch-site", "").lower() == "cross-site":
        return False
    origin = request.headers.get("origin")
    if not origin:
        return True
    source = urlparse(origin)
    target = urlparse(f"{request.url.scheme}://{request.headers.get('host', '')}")
    return (
        source.scheme in {"http", "https"}
        and source.scheme == target.scheme
        and source.hostname is not None
        and source.hostname.rstrip(".").lower() == (target.hostname or "").rstrip(".").lower()
        and source.port == target.port
    )


def _describe_websocket_connection(websocket: WebSocket) -> dict[str, Any]:
    client_address = websocket.client.host if websocket.client else ""
    client_port = websocket.client.port if websocket.client else None
    server_endpoint = websocket.scope.get("server")
    local_address = (
        str(server_endpoint[0])
        if isinstance(server_endpoint, (list, tuple)) and server_endpoint
        else ""
    )
    requested_host = urlparse(f"//{websocket.headers.get('host', '')}").hostname or ""
    discovered_addresses = discover_ipv4_addresses()
    local_addresses = {item.address: item for item in discovered_addresses}
    if local_address not in local_addresses and requested_host in local_addresses:
        local_address = requested_host
    route = local_addresses.get(local_address)
    reply_route = route
    # A default source is useful for choosing the QR, but cannot establish
    # which interface handles replies to this particular client.
    if (
        route
        and route.route_metric is not None
        and not route.route_preferred
        and route.conflicting_interfaces
    ):
        reply_route = next(
            (
                item
                for item in discovered_addresses
                if item.network == route.network
                and item.route_preferred
                and item.route_metric is not None
                and item.route_metric < route.route_metric
            ),
            route,
        )
    return {
        "client_address": client_address,
        "client_port": client_port,
        "local_address": local_address or requested_host,
        "requested_host": requested_host,
        "interface": route.interface if route else "",
        "kind": route.kind if route else "network",
        "reply_interface": reply_route.interface if reply_route else "",
        "reply_kind": reply_route.kind if reply_route else "network",
        "route_conflict": bool(route and route.conflicting_interfaces),
        "connected_at": utc_now_iso(),
    }


def _remember_successful_advertise_host(
    runtime: Runtime,
    connection: dict[str, Any],
) -> None:
    """Prefer a host that a mobile browser has proved it can reach."""
    requested_host = str(connection.get("requested_host") or "").rstrip(".").lower()
    if not requested_host:
        return
    available_hosts = {
        item.address.lower() for item in pairing_ipv4_addresses(discover_ipv4_addresses())
    }
    if runtime.mdns_status and runtime.mdns_status.supported:
        available_hosts.add(runtime.mdns_status.hostname.rstrip(".").lower())
    if requested_host in available_hosts:
        if runtime.store.config.server.preferred_advertise_host != requested_host:
            runtime.store.mutate(
                lambda config: setattr(
                    config.server,
                    "preferred_advertise_host",
                    requested_host,
                )
            )


def _safe_filename(name: str) -> str:
    name = Path(name).name.strip().replace("\x00", "")
    cleaned = SAFE_FILENAME_RE.sub("_", name).strip("._")
    return cleaned[:180] or f"upload_{secrets.token_hex(4)}"


def _create_unique_upload_file(directory: Path, filename: str) -> tuple[Path, BinaryIO]:
    base = directory / filename
    for attempt in range(32):
        target = (
            base
            if attempt == 0
            else base.with_name(f"{base.stem}_{secrets.token_hex(4)}{base.suffix}")
        )
        try:
            return target, target.open("xb")
        except FileExistsError:
            continue
    raise OSError("Could not choose a safe file name.")


def _bearer_token(authorization: str | None) -> str | None:
    if not authorization:
        return None
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token:
        return None
    return token.strip()


_COMPONENT_WIDTHS = {"small": 3, "medium": 6, "large": 6, "wide": 12, "full": 12}
_COMPONENT_HEIGHTS = {"small": 1, "medium": 1, "large": 2, "wide": 1, "full": 2}
_MINIMUM_COMPONENT_HEIGHTS = {
    "touchpad": 3,
    "keyboard": 4,
    "slider": 2,
    "dial": 3,
    "transfer": 6,
    "joystick": 4,
    "sensor": 4,
    "feedback": 1,
}
_MINIMUM_COMPONENT_SPANS = {
    "button": (3, 1),
    "touchpad": (6, 3),
    "keyboard": (6, 4),
    "slider": (6, 2),
    "dial": (3, 3),
    "transfer": (6, 6),
    "joystick": (6, 4),
    "sensor": (6, 4),
    "feedback": (3, 1),
}
_COMPONENT_CREATION_DEFAULTS = {
    "button": ("Button", "play", "medium"),
    "touchpad": ("Trackpad", "trackpad", "full"),
    "keyboard": ("Keyboard", "keyboard", "full"),
    "slider": ("Slider", "sliders", "wide"),
    "dial": ("Dial", "dial", "large"),
    "transfer": ("Transfer", "transfer", "full"),
    "joystick": ("Joystick", "joystick", "full"),
    "sensor": ("Motion", "sensor", "full"),
    "feedback": ("Activity", "status", "medium"),
}
_ACTION_COMPONENT_TYPES = {"button", "slider", "dial"}
_COMPONENT_ACTION_TEMPLATES = {
    "button": ("create:media.play_pause", "Play / Pause", "media.play_pause"),
    "slider": ("create:audio.volume_set", "Volume", "audio.volume_set"),
    "dial": ("create:audio.volume_set", "Volume", "audio.volume_set"),
}


def _default_component_span(component: Component) -> tuple[int, int]:
    width = _COMPONENT_WIDTHS[component.size]
    height = max(
        _COMPONENT_HEIGHTS[component.size],
        _MINIMUM_COMPONENT_HEIGHTS.get(component.type, 1),
    )
    return width, height


def _resolved_workspace_layout(
    config: AppConfig,
    device: Device,
    workspace: Workspace,
) -> WorkspaceLayout:
    saved = device.workspace_layouts.get(workspace.id) or config.workspace_layouts.get(
        workspace.id
    )
    components_by_id = {component.id: component for component in workspace.components}
    saved_is_usable = saved is not None and all(
        placement.component_id in components_by_id
        and placement.column_span
        >= _MINIMUM_COMPONENT_SPANS[components_by_id[placement.component_id].type][0]
        and placement.row_span
        >= _MINIMUM_COMPONENT_SPANS[components_by_id[placement.component_id].type][1]
        for placement in saved.placements
    )
    saved_by_id = {
        placement.component_id: placement
        for placement in (saved.placements if saved_is_usable else [])
    }
    placements = [
        saved_by_id[component.id]
        for component in workspace.components
        if component.id in saved_by_id
    ]
    for component in workspace.components:
        if component.id in saved_by_id:
            continue
        column_span, row_span = _default_component_span(component)
        placed = False
        for row in range(1_000):
            for column in range(13 - column_span):
                candidate = ComponentPlacement(
                    component_id=component.id,
                    column=column,
                    row=row,
                    column_span=column_span,
                    row_span=row_span,
                )
                if not any(candidate.overlaps(existing) for existing in placements):
                    placements.append(candidate)
                    placed = True
                    break
            if placed:
                break
        if not placed:
            raise ValueError("workspace has too many components to place")
    return WorkspaceLayout(placements=placements)


def _device_profile_payloads(config: AppConfig, device: Device) -> list[dict[str, Any]]:
    allowed = set(device.allowed_profile_ids)
    profiles: list[dict[str, Any]] = []
    for profile in config.profiles:
        if profile.id not in allowed:
            continue
        profile_payload = profile.model_dump(mode="json")
        workspace_payloads = {item["id"]: item for item in profile_payload["workspaces"]}
        for workspace in profile.workspaces:
            workspace_payloads[workspace.id]["layout"] = _resolved_workspace_layout(
                config,
                device,
                workspace,
            ).model_dump(mode="json")
        profiles.append(profile_payload)
    return profiles


def _preset_ids_for_device(config: AppConfig, device: Device) -> set[str]:
    allowed_profiles = set(device.allowed_profile_ids)
    preset_ids: set[str] = set()
    for profile in config.profiles:
        if profile.id not in allowed_profiles:
            continue
        for workspace in profile.workspaces:
            for component in workspace.components:
                preset_id = component.config.get("action_preset_id")
                if preset_id:
                    preset_ids.add(str(preset_id))
    return preset_ids


def _component_for_device(config: AppConfig, device: Device, component_id: str):
    allowed_profiles = set(device.allowed_profile_ids)
    for profile in config.profiles:
        if profile.id not in allowed_profiles:
            continue
        for workspace in profile.workspaces:
            for component in workspace.components:
                if component.id == component_id:
                    return component
    return None


def _qr_data_url(value: str) -> str:
    image = qrcode.make(value)
    output = io.BytesIO()
    image.save(output, format="PNG")
    encoded = base64.b64encode(output.getvalue()).decode("ascii")
    return f"data:image/png;base64,{encoded}"


class PairingRequest(BaseModel):
    advertise_host: str | None = None
    transport: Literal["web", "bluetooth", "wifi"] = "web"


class ProfileSelection(BaseModel):
    profile_id: str


class ConfigEnvelope(BaseModel):
    config: AppConfig


class DisconnectRequest(BaseModel):
    device_id: str | None = None


class LifecycleRequest(BaseModel):
    action: LifecycleAction
    public_wifi: bool | None = None


def create_app(
    *,
    data_dir: Path | None = None,
    project_dir: Path | None = None,
    advertise_host: str | None = None,
    bind_host: str = "0.0.0.0",
    port: int = 8765,
    scheme: str = "http",
    mock_input: bool = False,
    testing: bool = False,
    allow_pairing_code: bool = False,
    connection_mode: ConnectionMode = DEFAULT_CONNECTION_MODE,
    public_wifi: bool = False,
    enable_mdns: bool = True,
    enable_bluetooth: bool = True,
    enable_display: bool = True,
    enable_file_transfer: bool = True,
    lifecycle_handler: LifecycleHandler | None = None,
    build_id: str | None = None,
) -> FastAPI:
    if connection_mode not in {"bluetooth", "wifi", "both"}:
        raise ValueError("Unknown connection mode")
    if connection_mode == "bluetooth":
        enable_mdns = False
        bind_host = "127.0.0.1"
    elif connection_mode == "wifi":
        if not 1 <= port <= 65534:
            raise ValueError("Wi-Fi版のHTTPポートは1〜65534で指定してください。")
        enable_bluetooth = False
    store = ConfigStore(data_dir)
    if public_wifi and connection_mode != "wifi":
        raise ValueError("公共Wi-Fi設定はWi-Fi版でのみ使えます。")
    # Keep the local exposure policy outside imported or remotely edited profiles.
    public_wifi_locked = public_wifi
    if connection_mode == "wifi" and (store.data_dir / PUBLIC_WIFI_MARKER).exists():
        public_wifi = True
    if public_wifi:
        enable_mdns = False
    resolved_project_dir = Path(project_dir or PROJECT_DIR).resolve()
    ensure_local_asset_directories()
    discovered_addresses = discover_ipv4_addresses()
    pairing_addresses = pairing_ipv4_addresses(discovered_addresses)
    available_hosts = {item.address for item in pairing_addresses}
    stable_hosts = {f"{store.config.server.local_hostname}.local"} if enable_mdns else set()
    valid_preferred_hosts = available_hosts | stable_hosts
    stored_host = store.config.server.preferred_advertise_host
    selected_host = advertise_host
    if selected_host is None and stored_host in valid_preferred_hosts:
        selected_host = stored_host
    resolved_host = choose_advertise_host(selected_host)
    saved_host = resolved_host if resolved_host in valid_preferred_hosts else None
    if stored_host != saved_host:
        store.mutate(
            lambda config: setattr(
                config.server,
                "preferred_advertise_host",
                saved_host,
            )
        )
    capabilities = detect_capabilities(mock_input=mock_input)
    try:
        input_backend = _make_input_backend(mock_input)
    except Exception as exc:
        if not testing:
            capabilities["pointer_input"] = {
                "supported": False,
                "reason": f"Could not start input service: {exc}",
                "quality": "unknown",
            }
            capabilities["keyboard_input"] = dict(capabilities["pointer_input"])
        input_backend = MockInputBackend()
    runtime = Runtime(
        store=store,
        project_dir=resolved_project_dir,
        advertise_host=resolved_host,
        port=port,
        scheme=scheme,
        bind_host="127.0.0.1" if public_wifi else bind_host,
        public_wifi=public_wifi,
        public_wifi_locked=public_wifi_locked,
        display_enabled=enable_display,
        file_transfer_enabled=enable_file_transfer,
        testing=testing,
        connection_mode=connection_mode,
        mock_input=mock_input,
        capabilities=capabilities,
        input_backend=input_backend,
        applications=[item.as_dict() for item in discover_applications()],
        build_id=build_id or build_identifier(resolved_project_dir),
        lifecycle_handler=lifecycle_handler,
    )
    runtime.actions = ActionRunner(
        store,
        input_backend,
        capabilities,
        transfer_base_dir=(
            store.data_dir if getattr(sys, "frozen", False) else resolved_project_dir
        ),
    )
    bluetooth_requested = enable_bluetooth and store.config.server.bluetooth_enabled
    if bluetooth_requested and not testing:
        runtime.bluetooth_service = create_bluetooth_service(
            store.config.server.bluetooth_service_uuid,
            lambda connection: _handle_bluetooth_client(runtime, connection),
        )
        if runtime.bluetooth_service is None:
            runtime.bluetooth_status = BluetoothServiceStatus(
                state="unsupported",
                supported=False,
                reason="Bluetooth RFCOMM unavailable on this platform.",
                service_uuid=store.config.server.bluetooth_service_uuid,
            )
        else:
            try:
                runtime.bluetooth_identity = HostTlsIdentity.load_or_create(
                    store.data_dir,
                    store.config.server.local_hostname,
                )
            except HostIdentityError as exc:
                runtime.bluetooth_service = None
                runtime.bluetooth_status = BluetoothServiceStatus(
                    state="error",
                    supported=False,
                    reason=f"Could not prepare Bluetooth identity: {exc}",
                    service_uuid=store.config.server.bluetooth_service_uuid,
                    last_error=str(exc),
                )
            else:
                runtime.bluetooth_status = runtime.bluetooth_service.status
    else:
        runtime.bluetooth_status = BluetoothServiceStatus(
            state="disabled",
            supported=False,
            reason=(
                "Bluetooth is off during tests."
                if testing
                else "Bluetooth is off."
            ),
            service_uuid=store.config.server.bluetooth_service_uuid,
        )
    runtime.capabilities["bluetooth_rfcomm"] = {
        "supported": runtime.bluetooth_status.supported,
        "reason": runtime.bluetooth_status.reason,
        "quality": "observed" if runtime.bluetooth_service else "unknown",
    }
    if connection_mode == "wifi":
        runtime.bluetooth_identity = HostTlsIdentity.load_or_create(
            store.data_dir, store.config.server.local_hostname,
        )
        runtime.wifi_service = WifiService(
            bind_host, port + 1,
            lambda connection: _handle_bluetooth_client(runtime, connection),
        )
    if enable_mdns and not testing:
        server_settings = store.config.server
        runtime.mdns_advertiser = MdnsAdvertiser(
            hostname=server_settings.local_hostname,
            port=port,
            addresses=pairing_addresses,
            display_name=server_settings.display_name,
            scheme=scheme,
        )

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        runtime.event_loop = asyncio.get_running_loop()

        remove_stale_bluetooth_uploads(_transfer_directory(runtime))

        def desktop_activity(reason: str) -> None:
            loop = runtime.event_loop
            if loop and not loop.is_closed():
                loop.call_soon_threadsafe(
                    lambda: asyncio.create_task(_handle_desktop_keyboard_activity(runtime, reason))
                )

        runtime.input_backend.start_activity_monitor(desktop_activity)  # type: ignore[union-attr]
        if runtime.mdns_advertiser:
            runtime.mdns_status = await asyncio.to_thread(runtime.mdns_advertiser.start)
        if runtime.bluetooth_service:
            await runtime.bluetooth_service.start()
            runtime.capabilities["bluetooth_rfcomm"] = {
                "supported": runtime.bluetooth_status.supported,
                "reason": runtime.bluetooth_status.reason,
                "quality": "observed",
            }
        try:
            if runtime.wifi_service:
                await runtime.wifi_service.start()
            yield
        finally:
            runtime.input_backend.stop_activity_monitor()  # type: ignore[union-attr]
            runtime.event_loop = None
            if runtime.display_stream:
                await runtime.display_stream.close()
            await runtime.disconnect_active(code=1001, reason="Server shutdown")
            if runtime.actions:
                runtime.actions.stop()
            if runtime.mdns_advertiser:
                await asyncio.to_thread(runtime.mdns_advertiser.stop)
            if runtime.bluetooth_service:
                await runtime.bluetooth_service.stop()
            if runtime.wifi_service:
                await runtime.wifi_service.stop()

    app = FastAPI(title="Praxis", version=__version__, lifespan=lifespan)
    app.state.runtime = runtime
    if runtime.display_enabled:
        from .display.routes import install_display_routes

        install_display_routes(app, runtime)
    app.add_middleware(GZipMiddleware, minimum_size=500, compresslevel=5)

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        if not runtime.display_enabled and request.url.path.startswith("/static/display."):
            return Response(status_code=404)
        if not runtime.file_transfer_enabled and request.url.path.startswith(
            ("/api/mobile/upload", "/api/mobile/files")
        ):
            return Response(status_code=404)
        if runtime.connection_mode == "bluetooth" or runtime.public_wifi:
            path = request.url.path
            if (
                not _client_is_loopback(request, runtime.testing)
                or path in {"/", "/pair", "/pair/start", "/mobile", "/api/pair", "/api/resume"}
                or path.startswith("/api/mobile/")
            ):
                detail = "Use the Android app on public Wi-Fi." if runtime.public_wifi else "Bluetooth only."
                return JSONResponse({"detail": detail}, status_code=403)
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault("Cross-Origin-Resource-Policy", "same-origin")
        response.headers.setdefault("X-Permitted-Cross-Domain-Policies", "none")
        response.headers.setdefault("X-DNS-Prefetch-Control", "off")
        response.headers.setdefault(
            "Permissions-Policy",
            "camera=(), microphone=(), geolocation=(), "
            "accelerometer=(self), gyroscope=(self), magnetometer=(self), "
            "clipboard-read=(self), clipboard-write=(self)",
        )
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; "
            "script-src 'self'; "
            "style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data:; "
            "connect-src 'self' ws: wss:; "
            "media-src 'self' blob:; "
            "font-src 'self'; "
            "object-src 'none'; "
            "base-uri 'none'; "
            "frame-ancestors 'none'; "
            "form-action 'self'",
        )
        if request.url.path.startswith("/static/"):
            cache_control = (
                "public, max-age=31536000, immutable"
                if request.query_params.get("v")
                else "public, max-age=0, must-revalidate"
            )
            response.headers.setdefault("Cache-Control", cache_control)
        elif (
            request.url.path.startswith("/api/")
            or request.url.path.startswith("/user-icons/")
            or request.url.path
            in {
                "/",
                "/pair",
                "/pair/start",
                "/mobile",
                "/display",
                "/admin",
                "/sw.js",
                "/manifest.webmanifest",
                "/favicon.ico",
            }
        ):
            response.headers.setdefault("Cache-Control", "no-store")
        return response

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    async def require_admin(request: Request) -> None:
        if not _client_is_loopback(request, runtime.testing):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN, detail="Open this page on the PC running Praxis."
            )
        if not _admin_host_is_allowed(request, runtime.testing):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN, detail="Invalid settings host."
            )
        if not _admin_origin_is_allowed(request):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Cross-site changes are blocked.",
            )
        if request.url.path.startswith("/api/admin/"):
            supplied_token = request.headers.get(ADMIN_TOKEN_HEADER, "")
            if not secrets.compare_digest(supplied_token, runtime.admin_token):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN, detail="Invalid settings token."
                )

    async def require_session(
        authorization: str | None = Header(default=None),
    ) -> tuple[Session, Device]:
        token = _bearer_token(authorization)
        session = runtime.sessions.get(token)
        if not session:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED, detail="Session expired."
            )
        config = runtime.store.config
        device = config.find_device(session.device_id)
        if not device or not device.enabled:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Device disabled.")
        return session, device

    @app.get("/", response_class=HTMLResponse)
    async def pairing_required_page() -> HTMLResponse:
        return HTMLResponse(
            (TEMPLATE_DIR / "pair_required.html").read_text(encoding="utf-8"),
            status_code=status.HTTP_401_UNAUTHORIZED,
        )

    def mobile_html() -> HTMLResponse:
        page = (TEMPLATE_DIR / "mobile.html").read_text(encoding="utf-8")
        if not runtime.display_enabled:
            page = "\n".join(line for line in page.splitlines()
                             if "/static/display." not in line and 'id="displayButton"' not in line)
        if allow_pairing_code and scheme == "https":
            page = page.replace('<body class="mobile-body">', '<body class="mobile-body" data-mail>')
            page = page.replace('id="codeForm" hidden', 'id="codeForm"')
            if not runtime.display_enabled:
                page = page.replace('<html lang="en">', '<html lang="en" data-code-only>')
        return HTMLResponse(page)

    @app.get("/pair", response_class=HTMLResponse)
    async def mobile_page(t: str | None = None) -> HTMLResponse:
        if not t or not runtime.pair_tokens.reserve(t, PAIRING_SCAN_GRACE_SECONDS):
            return HTMLResponse(
                (TEMPLATE_DIR / "pair_required.html").read_text(encoding="utf-8"),
                status_code=status.HTTP_401_UNAUTHORIZED,
            )
        return mobile_html()

    @app.get("/mobile", response_class=HTMLResponse)
    async def remembered_mobile_page() -> HTMLResponse:
        return mobile_html()

    @app.get("/pair/start", response_class=HTMLResponse)
    async def pairing_start_page(t: str) -> HTMLResponse:
        if not runtime.pair_tokens.reserve(t, PAIRING_SCAN_GRACE_SECONDS):
            return HTMLResponse(
                (TEMPLATE_DIR / "pair_required.html").read_text(encoding="utf-8"),
                status_code=status.HTTP_401_UNAUTHORIZED,
            )
        page = (TEMPLATE_DIR / "pair_start.html").read_text(encoding="utf-8")
        page = page.replace("{{PAIR_TOKEN_HTML}}", escape(t, quote=True))
        return HTMLResponse(page.replace("{{PAIR_TOKEN_URL}}", quote(t, safe="")))

    @app.get("/admin", response_class=HTMLResponse, dependencies=[Depends(require_admin)])
    async def admin_page() -> HTMLResponse:
        page = (TEMPLATE_DIR / "admin.html").read_text(encoding="utf-8")
        return HTMLResponse(
            page.replace("{{ADMIN_TOKEN}}", escape(runtime.admin_token, quote=True))
        )

    @app.get("/manifest.webmanifest")
    async def manifest() -> Response:
        manifest_path = STATIC_DIR / "manifest.webmanifest"
        payload = json.loads(manifest_path.read_text(encoding="utf-8"))
        if not (allow_pairing_code and scheme == "https"):
            payload.pop("share_target", None)
        return JSONResponse(payload, media_type="application/manifest+json",
                            headers={"Cache-Control": "no-cache"})

    @app.get("/favicon.ico", include_in_schema=False)
    async def favicon() -> FileResponse:
        return FileResponse(STATIC_DIR / "favicon.ico", media_type="image/x-icon")

    @app.get("/sw.js")
    async def service_worker() -> FileResponse:
        return FileResponse(STATIC_DIR / "sw.js", media_type="text/javascript")

    @app.get("/user-icons/{filename}")
    async def user_icon(filename: str) -> FileResponse:
        path = resolve_icon(filename)
        if path is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Icon not found."
            )
        media_types = {
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".png": "image/png",
            ".webp": "image/webp",
        }
        return FileResponse(path, media_type=media_types[path.suffix.lower()])

    @app.get("/api/info")
    async def public_info() -> dict[str, Any]:
        return {
            "application": "praxis",
            "public_wifi": runtime.public_wifi,
            "name": runtime.store.config.server.display_name,
            "version": runtime.version,
            "build_id": runtime.build_id,
            "instance_id": runtime.instance_id,
            "secure_context_recommended": True,
        }

    @app.post("/api/pair", response_model=SessionResponse)
    async def pair_device(payload: PairRequest) -> SessionResponse:
        if not runtime.pair_tokens.consume(payload.pair_token):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Code expired or invalid. Scan a new code.",
            )
        device, device_secret = _new_device_registration(
            runtime,
            name=payload.device_name,
            platform=payload.platform,
            user_agent=payload.user_agent,
        )
        session = runtime.sessions.issue(device.id, runtime.store.config.server.session_ttl_hours)
        return SessionResponse(
            device_id=device.id,
            device_secret=device_secret,
            session_token=session.token,
            expires_at=_iso(session.expires_at),
            bootstrap=build_mobile_payload(runtime, device),
        )

    @app.post("/api/resume", response_model=SessionResponse)
    async def resume_device(payload: ResumeRequest) -> SessionResponse:
        config = runtime.store.config
        device = config.find_device(payload.device_id)
        if (
            not device
            or not device.enabled
            or not verify_secret(payload.device_secret, device.secret_hash)
        ):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED, detail="Pair this device again."
            )
        if runtime.active_device_id not in {None, device.id}:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Another device is connected. Disconnect it on the PC first.",
            )
        if payload.pair_token:
            if not runtime.pair_tokens.consume(payload.pair_token):
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Code expired or invalid. Scan a new code.",
                )
        elif runtime.active_device_id is not None and not _within_reload_resume_window(device):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Scan a new QR code to reconnect.",
            )

        _mark_device_seen(runtime, device.id)
        session = runtime.sessions.issue(device.id, runtime.store.config.server.session_ttl_hours)
        return SessionResponse(
            device_id=device.id,
            session_token=session.token,
            expires_at=_iso(session.expires_at),
            bootstrap=build_mobile_payload(runtime, device),
        )

    @app.get("/api/mobile/bootstrap")
    async def mobile_bootstrap(
        auth: tuple[Session, Device] = Depends(require_session),
    ) -> dict[str, Any]:
        _session, device = auth
        return build_mobile_payload(runtime, device)

    @app.get("/api/mobile/shortcuts")
    @app.put("/api/mobile/shortcuts")
    async def mobile_shortcuts(
        request: Request, auth: tuple[Session, Device] = Depends(require_session),
    ) -> dict[str, Any]:
        return await shortcut_request(runtime, request, device_id=auth[1].id)

    @app.post("/api/mobile/watch-session")
    async def watch_session(request: Request, auth: tuple[Session, Device] = Depends(require_session)) -> dict[str, Any]:
        _, device = auth
        if runtime.active_device_id != device.id or runtime.scheme != "https":
            raise HTTPException(409, "Connect the phone first")
        body = await request.body()
        if len(body) > 4096:
            raise HTTPException(413, "Request too large")
        try:
            options = json.loads(body)
            epoch = options.get("epoch")
        except (ValueError, AttributeError):
            raise HTTPException(400, "Invalid request") from None
        if not isinstance(epoch, str) or not 1 <= len(epoch) <= 80:
            raise HTTPException(400, "Invalid epoch")
        registration = {}
        if options.get("independent") is True:
            presets = options.get("preset_ids", [])
            if (not isinstance(presets, list) or len(presets) > 12
                    or any(not isinstance(p, str) or p not in _preset_ids_for_device(runtime.store.config, device) for p in presets)):
                raise HTTPException(403, "Invalid Watch shortcuts")
            previous = options.get("watch_secret")
            secret = (previous if isinstance(previous, str) and len(previous) <= 128
                      and device.watch_secret_hash and verify_secret(previous, device.watch_secret_hash)
                      else secrets.token_urlsafe(40))
            digest = hash_secret(secret)
            def register(config):
                target = config.find_device(device.id)
                target.watch_secret_hash = digest
                target.watch_preset_ids = list(dict.fromkeys(presets))
            runtime.store.mutate(register)
            token, grant = runtime.watch_grants.issue(device.id, None, epoch,
                credential_hash=digest, preset_ids=tuple(presets))
            registration = {"device_id": device.id, "watch_secret": secret}
        else:
            token, grant = runtime.watch_grants.issue(device.id, runtime.connections.connection, epoch)
        return {**registration, "token": token, "expires_at": grant.expires_at,
                "origins": [f"https://{item.address}:{runtime.port}"
                            for item in pairing_ipv4_addresses(discover_ipv4_addresses())]}

    @app.post("/api/watch/session")
    async def renew_watch_session(request: Request, authorization: str | None = Header(default=None)) -> dict[str, Any]:
        # A dedicated Watch secret grants only pointer input and its assigned
        # shortcuts. It cannot resume a phone session or access admin endpoints.
        if runtime.scheme != "https":
            raise HTTPException(403, "HTTPS required")
        raw = await request.body()
        if len(raw) > 512:
            raise HTTPException(413, "Request too large")
        try:
            device_id = json.loads(raw).get("device_id")
        except (ValueError, AttributeError):
            raise HTTPException(400, "Invalid request") from None
        device = runtime.store.config.find_device(device_id) if isinstance(device_id, str) else None
        secret = _bearer_token(authorization) or ""
        if (not device or not device.enabled or not device.watch_secret_hash
                or len(secret) > 128 or not verify_secret(secret, device.watch_secret_hash)):
            raise HTTPException(401, "Watch registration revoked")
        if runtime.active_device_id not in {None, device.id}:
            raise HTTPException(409, "Another device is controlling this PC")
        # Replace the previous independent lease, including its replay/order
        # state, so background/foreground cycles cannot exhaust the grant limit.
        for key, old in list(runtime.watch_grants.values.items()):
            if old.device_id == device.id and old.credential_hash == device.watch_secret_hash:
                old.expires_at = 0
                if old.release_task:
                    old.release_task.cancel()
                if old.dragging:
                    runtime.input_backend.button_up('left')
                runtime.watch_grants.values.pop(key)
        token, grant = runtime.watch_grants.issue(device.id, None, secrets.token_urlsafe(24),
            credential_hash=device.watch_secret_hash, preset_ids=tuple(device.watch_preset_ids))
        return {"token": token, "epoch": grant.epoch, "expires_at": grant.expires_at,
                "preset_ids": device.watch_preset_ids, "bootstrap": build_mobile_payload(runtime, device)}

    @app.post("/api/watch/input")
    async def watch_input(request: Request, authorization: str | None = Header(default=None)) -> dict[str, Any]:
        started = time.perf_counter()
        grant = runtime.watch_grants.values.get(_bearer_token(authorization) or "")
        if grant is None:
            raise HTTPException(401, "Invalid Watch capability")
        raw = await request.body()
        body_received = time.perf_counter()
        body = decode_input(raw, request.headers.get('x-praxis-input'))
        message = grant.validate(body, runtime.connections.connection)
        collector = WatchReplyCollector()
        async def execute_input():
            # Recheck after an out-of-order request has waited: disconnect,
            # expiration and permission changes must stop queued input as well.
            if ((grant.credential_hash is None and runtime.connections.connection is not grant.connection)
                    or grant.expires_at <= time.time() or body['expires_at'] <= time.time()):
                raise HTTPException(401, "Phone connection expired")
            device = runtime.store.config.find_device(grant.device_id)
            if not device or not device.enabled:
                raise HTTPException(403, "Device disabled")
            if grant.credential_hash is not None:
                if device.watch_secret_hash != grant.credential_hash:
                    raise HTTPException(401, "Watch registration revoked")
                if runtime.active_device_id not in {None, device.id}:
                    raise HTTPException(409, "Another device is controlling this PC")
                if message['type'] == 'action' and message.get('preset_id') not in device.watch_preset_ids:
                    raise HTTPException(403, "Watch shortcut revoked")
            if message['type'] in WATCH_INPUT and (
                not _permission(device, Permission.INPUT_POINTER)
                or not runtime.capabilities.get("pointer_input", {}).get("supported")
            ):
                raise HTTPException(403, "Pointer permission unavailable")
            await handle_mobile_message(runtime, collector, grant.device_id, message)
            error = next((item for item in collector.messages if item.get('type') == 'error'), None)
            if message['type'] == 'action':
                result = next((item.get('result', {}) for item in collector.messages if item.get('type') == 'action_result'), {})
                if result.get('status') != 'ok':
                    raise HTTPException(409, "Shortcut did not complete; do not replay")
            if collector.closed or error:
                raise HTTPException(409, "Input was not applied")
            grant.renew_drag(str(message['type']), runtime.input_backend)
            if message['type'] in WATCH_INPUT:
                now = time.perf_counter()
                if grant.last_input_at is not None and 0 < now - grant.last_input_at < 0.5:
                    key = f'{grant.device_id}:watch_input_period:live'
                    values = runtime.native_metrics.get(key, {}).get('samples_ms', [])
                    row = measurement({'source': 'watch_input_period', 'phase': 'live',
                                       'samples_ms': (values + [(now - grant.last_input_at) * 1000])[-30:]})
                    runtime.native_metrics[key] = {**row, 'at': utc_now_iso()}
                grant.last_input_at = now
        await grant.execute(body, execute_input)
        error = next((item for item in collector.messages if item.get("type") == "error"), None)
        ok = not collector.closed and error is None
        if isinstance(body.get('input_rtts_ms'), list) and 1 <= len(body['input_rtts_ms']) <= 8:
            key = f'{grant.device_id}:watch_direct:live'
            values = runtime.native_metrics.get(key, {}).get('samples_ms', [])
            row = measurement({'source': 'watch_direct', 'phase': 'live',
                               'samples_ms': (values + body['input_rtts_ms'])[-30:],
                               'request_encoding': 'header' if 'x-praxis-input' in request.headers else 'body'})
            if row:
                runtime.native_metrics[key] = {**row, 'at': utc_now_iso()}
        finished = time.perf_counter()
        if message["type"] == "diagnostic_echo":
            key = f"{grant.device_id}:watch_server:live"
            previous = runtime.native_metrics.get(key, {})
            timings = previous.get("timings_ms", {})
            result = measurement({"source": "watch_server", "phase": "live",
                                  "samples_ms": (previous.get("samples_ms", []) + [(finished - started) * 1000])[-30:],
                                  "timings_ms": {
                                      "body_receive": (timings.get("body_receive", []) + [(body_received - started) * 1000])[-30:],
                                      "processing": (timings.get("processing", []) + [(finished - body_received) * 1000])[-30:],
                                  }})
            if result:
                runtime.native_metrics[key] = {**result, "at": utc_now_iso()}
                while len(runtime.native_metrics) > 32:
                    runtime.native_metrics.pop(next(iter(runtime.native_metrics)))
        while len(runtime.native_metrics) > 32:
            runtime.native_metrics.pop(next(iter(runtime.native_metrics)))
        return {"ok": ok, "epoch": grant.epoch, "order": body.get('order'), "max_in_flight": input_window(),
                "message": error.get("message", "") if error else "",
                "server_ms": (time.perf_counter() - started) * 1000}

    @app.get("/api/mobile/routes")
    async def mobile_routes(auth: tuple[Session, Device] = Depends(require_session)) -> dict[str, Any]:
        # Separate short-lived capability can ONLY identify this server, never operate it.
        probe = runtime.route_probes.issue(secrets.token_urlsafe(32), 1 / 60)
        return {"ticket": probe.token, "proof": probe.device_id,
                "origins": [f"https://{item.address}:{runtime.port}"
                            for item in pairing_ipv4_addresses(discover_ipv4_addresses())]
                if runtime.scheme == "https" else []}

    @app.get("/api/route-probe")
    async def route_probe(ticket: str = "") -> dict[str, str]:
        probe = runtime.route_probes.get(ticket)
        if probe is None:
            raise HTTPException(status_code=403, detail="Invalid route probe")
        return {"proof": probe.device_id}

    @app.post("/api/mobile/profile")
    async def select_profile(
        payload: ProfileSelection,
        auth: tuple[Session, Device] = Depends(require_session),
    ) -> dict[str, str]:
        _session, device = auth
        if payload.profile_id not in device.allowed_profile_ids:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Profile access denied.",
            )

        def update(candidate: AppConfig) -> None:
            target = candidate.find_device(device.id)
            if target:
                target.active_profile_id = payload.profile_id

        runtime.store.mutate(update)
        return {"status": "ok", "profile_id": payload.profile_id}

    @app.post("/api/mobile/upload")
    async def upload_file(
        file: UploadFile = File(...),
        auth: tuple[Session, Device] = Depends(require_session),
    ) -> dict[str, Any]:
        _session, device = auth
        if Permission.FILE_UPLOAD not in device.permissions:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN, detail="Upload permission required."
            )
        if runtime.active_device_id not in {None, device.id}:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT, detail="Another device is connected."
            )
        config = runtime.store.config
        try:
            transfer_dir = _transfer_directory(runtime)
        except OSError as exc:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Could not create the transfer folder: {exc.strerror or exc}",
            ) from exc
        safe_name = _safe_filename(file.filename or "upload.bin")
        limit = config.server.max_upload_mb * 1024 * 1024
        written = 0
        target: Path | None = None
        try:
            target, output = _create_unique_upload_file(transfer_dir, safe_name)
            with output:
                while chunk := await file.read(1024 * 1024):
                    written += len(chunk)
                    if written > limit:
                        raise HTTPException(
                            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                            detail="File too large.",
                        )
                    output.write(chunk)
        except HTTPException:
            if target is not None:
                target.unlink(missing_ok=True)
            raise
        except OSError as exc:
            if target is not None:
                target.unlink(missing_ok=True)
            raise HTTPException(
                status_code=status.HTTP_507_INSUFFICIENT_STORAGE,
                detail="Could not save file on PC.",
            ) from exc
        assert target is not None
        return {
            "status": "ok",
            "name": target.name,
            "size": written,
            "saved_to": transfer_dir.name or "Transfer folder",
        }

    @app.get("/api/mobile/files")
    async def list_files(auth: tuple[Session, Device] = Depends(require_session)) -> dict[str, Any]:
        _session, device = auth
        if Permission.FILE_DOWNLOAD not in device.permissions:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN, detail="Download permission required."
            )
        transfer_dir = _transfer_directory(runtime)
        files = []
        for path in transfer_dir.iterdir():
            try:
                if path.is_file():
                    file_stat = path.stat()
                    files.append(
                        {
                            "name": path.name,
                            "size": file_stat.st_size,
                            "modified": file_stat.st_mtime,
                        }
                    )
            except OSError:
                continue
        files.sort(key=lambda item: item["modified"], reverse=True)
        return {"files": files[:100]}

    @app.get("/api/mobile/files/{filename}")
    async def download_file(
        filename: str,
        auth: tuple[Session, Device] = Depends(require_session),
    ) -> FileResponse:
        _session, device = auth
        if Permission.FILE_DOWNLOAD not in device.permissions:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN, detail="Download permission required."
            )
        transfer_dir = _transfer_directory(runtime)
        path = transfer_dir / _safe_filename(filename)
        if not path_is_within(path, transfer_dir) or not path.is_file():
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="File not found."
            )
        return FileResponse(path, filename=path.name)

    @app.get("/api/admin/state", dependencies=[Depends(require_admin)])
    async def admin_state() -> dict[str, Any]:
        return build_admin_payload(runtime)

    @app.get("/api/admin/support-report", dependencies=[Depends(require_admin)])
    async def export_support_report() -> Response:
        payload = json.dumps(
            build_support_report(runtime),
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        ).encode("utf-8")
        filename = datetime.now().strftime("praxis-support-%Y%m%d-%H%M%S.json")
        return Response(
            content=payload,
            media_type="application/json",
            headers={
                "Cache-Control": "no-store",
                "Content-Disposition": f'attachment; filename="{filename}"',
                "X-Content-Type-Options": "nosniff",
            },
        )

    @app.get("/api/admin/portable-settings", dependencies=[Depends(require_admin)])
    async def export_portable_settings() -> Response:
        try:
            payload = build_portable_archive(
                runtime.store.config,
                application_version=runtime.version,
            )
        except PortableConfigError as exc:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=str(exc),
            ) from exc
        filename = datetime.now().strftime("praxis-settings-%Y%m%d-%H%M%S.zip")
        return Response(
            content=payload,
            media_type="application/zip",
            headers={
                "Cache-Control": "no-store",
                "Content-Disposition": f'attachment; filename="{filename}"',
                "X-Content-Type-Options": "nosniff",
            },
        )

    @app.post("/api/admin/portable-settings", dependencies=[Depends(require_admin)])
    async def import_portable_settings(
        request: Request,
        confirmation: str | None = Header(
            default=None,
            alias="X-Praxis-Import-Confirm",
        ),
    ) -> dict[str, Any]:
        if confirmation != "replace-portable-settings":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Confirm before replacing settings.",
            )
        content_length = request.headers.get("content-length")
        if content_length:
            try:
                declared_length = int(content_length)
            except ValueError as exc:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Invalid content length.",
                ) from exc
            if declared_length > MAX_ARCHIVE_BYTES:
                raise HTTPException(
                    status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                    detail="Use a file under 32 MB.",
                )
        chunks: list[bytes] = []
        received = 0
        async for chunk in request.stream():
            received += len(chunk)
            if received > MAX_ARCHIVE_BYTES:
                raise HTTPException(
                    status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                    detail="Use a file under 32 MB.",
                )
            chunks.append(chunk)
        try:
            prepared = prepare_portable_import(b"".join(chunks), runtime.store.config)
            backup_path = runtime.store.backup("preimport")
            created_assets = install_portable_assets(prepared)
            try:
                runtime.store.replace(prepared.config)
            except Exception:
                for path in created_assets:
                    path.unlink(missing_ok=True)
                raise
        except PortableConfigError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=str(exc),
            ) from exc
        active_device = (
            runtime.store.config.find_device(runtime.active_device_id)
            if runtime.active_device_id
            else None
        )
        if runtime.active_device_id and (not active_device or not active_device.enabled):
            await runtime.disconnect_active(code=4000, reason="Device disabled")
        else:
            await _send_active(runtime, {"type": "config_changed"})
        result = build_admin_payload(runtime)
        result["import_summary"] = {
            "profiles": len(prepared.config.profiles),
            "actions": len(prepared.config.action_presets),
            "disabled_actions": prepared.disabled_action_count,
            "assets": len(prepared.assets),
            "backup": str(backup_path),
        }
        return result

    @app.get("/api/admin/applications", dependencies=[Depends(require_admin)])
    async def admin_applications() -> dict[str, Any]:
        runtime.applications = [item.as_dict() for item in discover_applications()]
        return {"applications": runtime.applications}

    @app.get("/api/admin/shortcuts", dependencies=[Depends(require_admin)])
    @app.put("/api/admin/shortcuts", dependencies=[Depends(require_admin)])
    async def admin_shortcuts(request: Request) -> dict[str, Any]:
        return await shortcut_request(runtime, request)

    @app.post("/api/admin/open-share", dependencies=[Depends(require_admin)])
    async def admin_open_share() -> dict[str, str]:
        try:
            transfer_dir = _transfer_directory(runtime)
            await asyncio.to_thread(open_path, transfer_dir)
        except PathOpenUnavailableError as exc:
            return {"status": "unavailable", "path": "", "message": str(exc)}
        except (OSError, subprocess.SubprocessError) as exc:
            return {
                "status": "error",
                "path": "",
                "message": f"Could not open shared folder: {exc}",
            }
        return {
            "status": "ok",
            "path": str(transfer_dir),
            "message": "Shared folder opened.",
        }

    @app.put("/api/admin/config", dependencies=[Depends(require_admin)])
    async def replace_config(payload: ConfigEnvelope) -> dict[str, Any]:
        # Shortcut edits have their own revision and may be newer than this form.
        payload.config.desktop_shortcuts = runtime.store.config.desktop_shortcuts
        runtime.store.replace(payload.config)
        active_device = (
            runtime.store.config.find_device(runtime.active_device_id)
            if runtime.active_device_id
            else None
        )
        if runtime.active_device_id and (not active_device or not active_device.enabled):
            await runtime.disconnect_active(code=4000, reason="Device disabled")
        else:
            await _send_active(runtime, {"type": "config_changed"})
        return build_admin_payload(runtime)

    @app.post("/api/admin/pairing", dependencies=[Depends(require_admin)])
    async def create_pairing(payload: PairingRequest) -> dict[str, Any]:
        if runtime.public_wifi and payload.transport != "wifi":
            raise HTTPException(status_code=403, detail="Use the Android app on public Wi-Fi.")
        if (runtime.connection_mode == "bluetooth" and payload.transport != "bluetooth") or (
            runtime.connection_mode == "wifi" and payload.transport == "bluetooth"
        ):
            raise HTTPException(status_code=403, detail="Connection method unavailable.")
        if payload.transport == "bluetooth":
            identity = runtime.bluetooth_identity
            bluetooth = runtime.bluetooth_status
            if identity is None or not bluetooth.supported or not bluetooth.adapter_address:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=bluetooth.reason or "Bluetooth unavailable.",
                )
            token = runtime.bluetooth_pair_tokens.current() or runtime.bluetooth_pair_tokens.issue(
                PAIRING_QR_TTL_SECONDS
            )
            pairing = build_bluetooth_pairing_payload(
                host_id=runtime.store.config.server.local_hostname,
                host_name=runtime.store.config.server.display_name,
                service_uuid=bluetooth.service_uuid,
                adapter_address=bluetooth.adapter_address,
                identity=identity,
                token=token,
            )
            raw = json.dumps(pairing, ensure_ascii=False, separators=(",", ":"))
            return {
                "transport": "bluetooth",
                "payload": pairing,
                "expires_at": _iso(token.expires_at),
                "qr_data_url": _qr_data_url(raw),
            }
        host = payload.advertise_host or runtime.preferred_advertise_host
        available = {item.address for item in pairing_ipv4_addresses(discover_ipv4_addresses())}
        if runtime.mdns_status and runtime.mdns_status.supported:
            available.add(runtime.mdns_status.hostname)
        if host not in available and not runtime.testing:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Route unavailable. Refresh connection options.",
            )
        if payload.advertise_host and runtime.store.config.server.preferred_advertise_host != host:
            runtime.store.mutate(
                lambda config: setattr(config.server, "preferred_advertise_host", host)
            )
        if payload.transport == "wifi":
            if runtime.wifi_service is None or runtime.bluetooth_identity is None:
                raise HTTPException(status_code=409, detail="Wi-Fi app service unavailable.")
            if runtime.public_wifi:
                token = runtime.bluetooth_pair_tokens.issue(PUBLIC_WIFI_QR_TTL_SECONDS)
            else:
                token = runtime.bluetooth_pair_tokens.current() or runtime.bluetooth_pair_tokens.issue(
                    PAIRING_QR_TTL_SECONDS
                )
            pairing = {
                "kind": "praxis-pair", "version": 1, "transport": "tcp",
                "host_id": runtime.store.config.server.local_hostname,
                "host_name": runtime.store.config.server.display_name,
                "address_hint": host, "port": runtime.wifi_service.port,
                "server_key_sha256": runtime.bluetooth_identity.spki_sha256,
                "pair_token": token.value, "expires_at": _iso(token.expires_at),
            }
            return {
                "transport": "wifi", "payload": pairing, "expires_at": _iso(token.expires_at),
                "qr_data_url": _qr_data_url(json.dumps(pairing, ensure_ascii=False)),
            }
        token = runtime.pair_tokens.current() or runtime.pair_tokens.issue(PAIRING_QR_TTL_SECONDS)
        url = f"{runtime.scheme}://{host}:{runtime.port}/pair?t={token.value}"
        return {
            "transport": "web",
            "url": url,
            "expires_at": _iso(token.expires_at),
            "qr_data_url": _qr_data_url(url),
        }

    @app.delete("/api/admin/pairing", dependencies=[Depends(require_admin)])
    async def cancel_public_pairing() -> dict[str, str]:
        if not runtime.public_wifi:
            raise HTTPException(status_code=409, detail="Public Wi-Fi is off.")
        token = runtime.bluetooth_pair_tokens.current()
        if token:
            runtime.bluetooth_pair_tokens.consume(token.value)
        return {"status": "ok"}

    @app.post("/api/admin/disconnect", dependencies=[Depends(require_admin)])
    async def admin_disconnect(payload: DisconnectRequest) -> dict[str, str]:
        if payload.device_id and runtime.active_device_id not in {None, payload.device_id}:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT, detail="Device disconnected."
            )
        await runtime.disconnect_active()
        return {"status": "ok"}

    @app.post("/api/admin/lifecycle", dependencies=[Depends(require_admin)])
    async def admin_lifecycle(payload: LifecycleRequest) -> JSONResponse:
        if runtime.lifecycle_handler is None:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Restart and quit are unavailable in this session.",
            )
        if runtime.lifecycle_action is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Already restarting or shutting down.",
            )
        if payload.public_wifi is not None and (
            payload.action != "restart" or runtime.connection_mode != "wifi" or runtime.public_wifi_locked
        ):
            raise HTTPException(status_code=409, detail="Network mode is fixed for this session.")
        try:
            if payload.public_wifi is not None:
                marker = runtime.store.data_dir / PUBLIC_WIFI_MARKER
                if payload.public_wifi:
                    marker.touch(mode=0o600)
                else:
                    marker.unlink(missing_ok=True)
            runtime.lifecycle_handler(payload.action)
        except (OSError, RuntimeError) as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=str(exc),
            ) from exc
        runtime.lifecycle_action = payload.action
        message = "Restarting Praxis." if payload.action == "restart" else "Quitting Praxis."
        return JSONResponse(
            status_code=status.HTTP_202_ACCEPTED,
            content={"status": "accepted", "action": payload.action, "message": message},
        )

    @app.post("/api/admin/test-haptics", dependencies=[Depends(require_admin)])
    async def admin_test_haptics() -> dict[str, Any]:
        socket = runtime.active_socket
        if socket is None or runtime.active_device_id is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="No phone connected.",
            )
        request_id = secrets.token_urlsafe(12)
        result_future: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        runtime.pending_haptic_tests[request_id] = result_future
        try:
            await socket.send_json({"type": "haptic_test", "request_id": request_id})
            try:
                result = await asyncio.wait_for(result_future, timeout=2.5)
            except TimeoutError:
                return {
                    "status": "no-response",
                    "message": "Phone did not respond. Open Praxis and try again.",
                }
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Could not send test vibration.",
            ) from exc
        finally:
            runtime.pending_haptic_tests.pop(request_id, None)

        if not result["supported"]:
            return {
                "status": "unsupported",
                "message": "This browser does not support vibration.",
            }
        if not result["user_activated"]:
            return {
                "status": "needs-interaction",
                "message": "Tap the phone screen and try again.",
            }
        if not result["accepted"]:
            return {
                "status": "rejected",
                "message": "Vibration disabled. Check browser and Android settings.",
            }
        return {
            "status": "accepted",
            "message": "Test vibration sent.",
        }

    @app.post("/api/admin/test-action/{preset_id}", dependencies=[Depends(require_admin)])
    async def test_action(preset_id: str) -> JSONResponse:
        preset = runtime.store.config.find_preset(preset_id)
        if not preset:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Action not found."
            )
        result = await runtime.actions.execute(preset, request_id="admin-test")  # type: ignore[union-attr]
        return JSONResponse(result.model_dump(mode="json"))

    @app.websocket("/ws/mobile")
    async def mobile_socket(websocket: WebSocket) -> None:
        if runtime.connection_mode == "bluetooth" or runtime.public_wifi:
            await websocket.close(code=4403, reason="Native app only")
            return
        token = websocket.query_params.get("session")
        session = runtime.sessions.get(token)
        if not session:
            await websocket.close(code=4401, reason="Unauthorized")
            return
        config = runtime.store.config
        device = config.find_device(session.device_id)
        if not device or not device.enabled:
            await websocket.close(code=4403, reason="Device disabled")
            return
        origin = websocket.headers.get("origin")
        host = websocket.headers.get("host")
        if origin and host and urlparse(origin).netloc != host:
            await websocket.close(code=4403, reason="Origin mismatch")
            return

        await websocket.accept()
        connection = _describe_websocket_connection(websocket)
        claim = await runtime.connections.claim(device.id, websocket, connection)
        if claim is None:
            await websocket.send_json({"type": "busy", "message": "Another device is connected."})
            await websocket.close(code=4409, reason="Another device is active")
            return
        old_socket = claim.replaced
        _remember_successful_advertise_host(runtime, connection)
        await _activate_connection(runtime, old_socket, websocket)
        if websocket.query_params.get("bootstrapped") == "1":
            await websocket.send_json({"type": "connected"})
        else:
            await websocket.send_json(
                {"type": "bootstrap", "payload": build_mobile_payload(runtime, device)}
            )

        try:
            while True:
                message = await websocket.receive_json()
                if not isinstance(message, dict):
                    continue
                should_close = await handle_mobile_message(runtime, websocket, device.id, message)
                if should_close:
                    break
        except (WebSocketDisconnect, RuntimeError, json.JSONDecodeError):
            pass
        finally:
            await _release_connection(runtime, claim.lease)

    return app


def _transfer_directory(runtime: Runtime) -> Path:
    configured = Path(
        os.path.expandvars(os.path.expanduser(runtime.store.config.server.transfer_directory))
    )
    if not configured.is_absolute():
        base_directory = (
            runtime.store.data_dir if getattr(sys, "frozen", False) else runtime.project_dir
        )
        configured = base_directory / configured
    configured.mkdir(parents=True, exist_ok=True)
    return configured


def _can_copy_selection(runtime: Runtime, device: Device) -> bool:
    return (
        _permission(device, Permission.INPUT_POINTER)
        and _permission(device, Permission.INPUT_KEYBOARD)
        and _permission(device, Permission.CLIPBOARD_WRITE)
        and bool(runtime.capabilities.get("keyboard_input", {}).get("supported"))
    )


def build_mobile_payload(runtime: Runtime, device: Device) -> dict[str, Any]:
    config = runtime.store.config
    profiles = _device_profile_payloads(config, device)
    if device.active_profile_id not in {profile["id"] for profile in profiles}:
        active_profile_id = profiles[0]["id"] if profiles else None
    else:
        active_profile_id = device.active_profile_id
    allowed_preset_ids = _preset_ids_for_device(config, device)
    presets = []
    for preset in config.action_presets:
        if preset.id not in allowed_preset_ids:
            continue
        item = preset.model_dump(mode="json")
        item["support"] = runtime.actions.preset_support(preset)  # type: ignore[union-attr]
        catalog = CATALOG_BY_TYPE.get(preset.action_type)
        item["required_permission"] = catalog["permission"].value if catalog else None
        item["accepts_value"] = bool(catalog and catalog.get("accepts_value"))
        if preset.action_type == "app.launch":
            item["icon_png"] = application_icon(str(preset.config.get("application_id", "")))
        presets.append(item)
    snapshot = {
        "server": {
            "name": config.server.display_name,
            "version": runtime.version,
            "public_wifi": runtime.public_wifi,
            "hide_unsupported": config.server.hide_unsupported_mobile_components,
            "max_upload_mb": config.server.max_upload_mb,
            "transfer_directory": str(_transfer_directory(runtime)) if runtime.file_transfer_enabled else "",
            "keyboard_sync_protocol": KEYBOARD_SYNC_PROTOCOL_VERSION,
            "copy_selection": _can_copy_selection(runtime, device),
            "surface_name_editing": True,
            "surface_application_editing": True,
            "surface_command_editing": True,
            "surface_structure_editing": True,
            "surface_layout_editing": True,
        },
        "device": {
            "id": device.id,
            "name": device.name,
            "platform": device.platform,
            "permissions": [item.value for item in device.permissions],
            "active_profile_id": active_profile_id,
        },
        "profiles": profiles,
        "action_presets": presets,
        "capabilities": runtime.capabilities,
    }
    if shortcuts.allowed(device):
        snapshot["shortcuts"] = shortcuts.mobile_items(runtime, config)
    revision_source = json.dumps(
        snapshot,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return {
        "revision": hashlib.sha256(revision_source).hexdigest()[:24],
        **snapshot,
        "state": runtime.actions.state_snapshot(),  # type: ignore[union-attr]
    }


def build_admin_payload(runtime: Runtime) -> dict[str, Any]:
    config = runtime.store.config
    current_pair_token = runtime.pair_tokens.current()
    current_bluetooth_pair_token = runtime.bluetooth_pair_tokens.current()
    discovered_addresses = discover_ipv4_addresses()
    pairing_addresses = {item.address for item in pairing_ipv4_addresses(discovered_addresses)}
    addresses = [
        {
            **item.__dict__,
            "pairing_eligible": item.address in pairing_addresses,
        }
        for item in discovered_addresses
    ]
    if runtime.mdns_status and runtime.mdns_status.supported:
        addresses.insert(
            0,
            {
                "interface": "mDNS",
                "address": runtime.mdns_status.hostname,
                "kind": "stable",
                "pairing_eligible": True,
            },
        )
    presets = []
    for preset in config.action_presets:
        item = preset.model_dump(mode="json")
        item["support"] = runtime.actions.preset_support(preset)  # type: ignore[union-attr]
        presets.append(item)
    config_dump = config.model_dump(mode="json")
    config_dump["action_presets"] = presets
    return {
        "config": config_dump,
        "catalog": [
            {
                **entry,
                "permission": entry["permission"].value,
            }
            for entry in ACTION_CATALOG
        ],
        "capabilities": runtime.capabilities,
        "applications": runtime.applications,
        "local_assets": asset_payload(),
        "network_addresses": addresses,
        "server": {
            "connection_mode": runtime.connection_mode,
            "public_wifi": runtime.public_wifi,
            "public_wifi_locked": runtime.public_wifi_locked,
            "wifi_port": runtime.wifi_service.port if runtime.wifi_service else None,
            "display_feedback": runtime.display_feedback,
            "native_metrics": runtime.native_metrics,
            "base_url": runtime.base_url,
            "advertise_host": runtime.advertise_host,
            "preferred_advertise_host": runtime.preferred_advertise_host,
            "bind_host": runtime.bind_host,
            "port": runtime.port,
            "scheme": runtime.scheme,
            "data_dir": str(runtime.store.data_dir),
            "config_path": str(runtime.store.config_path),
            "transfer_directory": str(_transfer_directory(runtime)),
            "pairing_token_expires_at": (
                _iso(current_pair_token.expires_at) if current_pair_token else None
            ),
            "bluetooth_pairing_token_expires_at": (
                _iso(current_bluetooth_pair_token.expires_at)
                if current_bluetooth_pair_token
                else None
            ),
            "active_device_id": runtime.active_device_id,
            "active_connection": runtime.active_connection,
            "input_backend": type(runtime.input_backend).__name__,
            "held_input": (
                runtime.input_backend.held_input_counts()
                if runtime.input_backend is not None
                else {"pointer_buttons": 0, "keyboard_keys": 0}
            ),
            "version": runtime.version,
            "build_id": runtime.build_id,
            "instance_id": runtime.instance_id,
            "lifecycle_available": runtime.lifecycle_handler is not None,
            "lifecycle_action": runtime.lifecycle_action,
            "mdns": {
                "hostname": runtime.stable_host,
                "supported": bool(runtime.mdns_status and runtime.mdns_status.supported),
                "reason": runtime.mdns_status.reason
                if runtime.mdns_status
                else "Checked at startup.",
            },
            "bluetooth": runtime.bluetooth_status.as_dict(),
        },
        "stream_state": runtime.latest_stream_state,
    }


def build_support_report(runtime: Runtime) -> dict[str, Any]:
    """Build an intentionally metadata-only report safe for user-controlled sharing."""
    config = runtime.store.config
    bluetooth = runtime.bluetooth_status
    workspaces = [workspace for profile in config.profiles for workspace in profile.workspaces]
    components = [component for workspace in workspaces for component in workspace.components]
    held_input = (
        runtime.input_backend.held_input_counts()
        if runtime.input_backend is not None
        else {"pointer_buttons": 0, "keyboard_keys": 0}
    )
    connection = runtime.active_connection or {}
    return {
        "format": "praxis-support-report",
        "format_version": 1,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "application": {
            "version": runtime.version,
            "build_id": runtime.build_id,
            "schema_version": config.schema_version,
            "packaged": bool(getattr(sys, "frozen", False)),
        },
        "platform": {
            "system": platform.system(),
            "release": platform.release(),
            "machine": platform.machine(),
            "python": f"{sys.version_info.major}.{sys.version_info.minor}",
        },
        "runtime": {
            "scheme": runtime.scheme,
            "port": runtime.port,
            "loopback_only": runtime.bind_host in {"127.0.0.1", "::1", "localhost"},
            "lifecycle_managed": runtime.lifecycle_handler is not None,
            "mdns_supported": bool(runtime.mdns_status and runtime.mdns_status.supported),
            "input_backend": type(runtime.input_backend).__name__,
            "data_directory_writable": os.access(runtime.store.data_dir, os.W_OK),
            "config_exists": runtime.store.config_path.is_file(),
        },
        "connection": {
            "active": runtime.active_device_id is not None,
            "kind": connection.get("kind"),
            "tls_version": connection.get("tls_version"),
            "held_input": held_input,
        },
        "bluetooth": {
            "state": bluetooth.state,
            "supported": bluetooth.supported,
            "adapter_pairable": bluetooth.adapter_pairable,
            "active_connections": bluetooth.active_connections,
            "accepted_connections": bluetooth.accepted_connections,
            "secured_connections": bluetooth.secured_connections,
            "authenticated_connections": bluetooth.authenticated_connections,
            "received_messages": bluetooth.received_messages,
            "max_pending_messages": bluetooth.max_pending_messages,
            "watchdog_disconnects": bluetooth.watchdog_disconnects,
            "last_connected_at": bluetooth.last_connected_at,
            "last_message_at": bluetooth.last_message_at,
            "last_watchdog_at": bluetooth.last_watchdog_at,
            "last_tls_version": bluetooth.last_tls_version,
            "has_last_disconnect_reason": bool(bluetooth.last_disconnect_reason),
            "has_last_error": bool(bluetooth.last_error),
        },
        "configuration_counts": {
            "devices": len(config.devices),
            "enabled_devices": sum(device.enabled for device in config.devices),
            "profiles": len(config.profiles),
            "workspaces": len(workspaces),
            "components": len(components),
            "shared_workspace_layouts": len(config.workspace_layouts),
            "actions": len(config.action_presets),
            "enabled_actions": sum(action.enabled for action in config.action_presets),
        },
        "capabilities": {
            name: bool(value.get("supported"))
            for name, value in sorted(runtime.capabilities.items())
        },
    }


async def _send_active(runtime: Runtime, message: dict[str, Any]) -> None:
    try:
        await runtime.connections.send(message)
    except Exception:
        pass


async def shortcut_request(
    runtime: Runtime, request: Request, *, device_id: str | None = None,
) -> dict[str, Any]:
    shortcuts.check_access(runtime, runtime.store.config, device_id)
    update = None
    if request.method == "PUT":
        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > 8192:
                raise HTTPException(413, "Shortcut settings are too large.")
            body.extend(chunk)
        try:
            update = shortcuts.ShortcutUpdate.model_validate_json(body)
        except ValueError:
            raise HTTPException(400, "Choose 1–6 shortcuts with valid labels.") from None
    async with runtime.shortcut_lock:
        discovered = await asyncio.to_thread(discover_applications)
        runtime.applications = [item.as_dict() for item in discovered]
        result = shortcuts.editor(runtime, device_id, update)
    if update and device_id is not None:
        return build_mobile_payload(runtime, runtime.store.config.find_device(device_id))
    if update:
        await _send_active(runtime, {"type": "config_changed"})
    return result


def _mobile_command_config(message: dict[str, Any]) -> dict[str, Any] | None:
    command = message.get("command")
    arguments = message.get("arguments", [])
    working_directory = message.get("working_directory", "")
    run_in_terminal = message.get("run_in_terminal", False)
    keep_terminal_open = message.get("keep_terminal_open", False)
    shell = message.get("shell", False)
    wait = message.get("wait", False)
    timeout_seconds = message.get("timeout_seconds", 60)
    if (
        not isinstance(command, str)
        or not 1 <= len(command.strip()) <= 2_048
        or not isinstance(arguments, list)
        or len(arguments) > 32
        or not isinstance(working_directory, str)
        or len(working_directory) > 2_048
        or not all(
            isinstance(value, bool)
            for value in [run_in_terminal, keep_terminal_open, shell, wait]
        )
        or not isinstance(timeout_seconds, int)
        or isinstance(timeout_seconds, bool)
        or not 1 <= timeout_seconds <= 300
        or (keep_terminal_open and not run_in_terminal)
        or (run_in_terminal and wait)
        or any(
            not isinstance(item, str)
            or len(item) > 1_024
            or any(ord(char) < 32 or ord(char) == 127 for char in item)
            for item in arguments
        )
        or any(
            any(ord(char) < 32 or ord(char) == 127 for char in value)
            for value in [command, working_directory]
        )
    ):
        return None
    return {
        "command": command.strip(),
        "arguments": arguments,
        "working_directory": working_directory.strip(),
        "run_in_terminal": run_in_terminal,
        "keep_terminal_open": keep_terminal_open,
        "shell": shell,
        "wait": wait,
        "timeout_seconds": timeout_seconds,
    }


def _cancel_keyboard_refresh(runtime: Runtime) -> None:
    refresh_task = runtime.keyboard_refresh_task
    runtime.keyboard_refresh_task = None
    if refresh_task and refresh_task is not asyncio.current_task():
        refresh_task.cancel()


async def _reset_active_keyboard(
    runtime: Runtime,
    reason: str,
    *,
    expected_session_id: str | None = None,
) -> None:
    session_id = runtime.active_keyboard_session_id
    if not session_id or (expected_session_id is not None and session_id != expected_session_id):
        return
    _cancel_keyboard_refresh(runtime)
    runtime.active_keyboard_session_id = None
    runtime.active_keyboard_component_id = None
    runtime.active_keyboard_state_version = 0
    runtime.active_keyboard_value = None
    runtime.active_keyboard_protocol = KEYBOARD_SYNC_PROTOCOL_VERSION
    runtime.actions.cancel_active_text_edit()  # type: ignore[union-attr]
    await _send_active(
        runtime,
        {
            "type": "keyboard_reset",
            "session_id": session_id,
            "reason": reason,
        },
    )


async def _refresh_active_keyboard(runtime: Runtime) -> None:
    session_id: str | None = None
    try:
        # Wait for the desktop application (and an IME, if present) to apply
        # the physical key before copying the field's resulting value.
        await asyncio.sleep(KEYBOARD_DESKTOP_SYNC_DEBOUNCE_SECONDS)
        session_id = runtime.active_keyboard_session_id
        component_id = runtime.active_keyboard_component_id
        state_version = runtime.active_keyboard_state_version
        if not session_id or not component_id:
            return
        text = await asyncio.wait_for(
            runtime.actions.capture_active_text(),  # type: ignore[union-attr]
            timeout=KEYBOARD_CAPTURE_TIMEOUT_SECONDS,
        )
        is_current = (
            runtime.active_keyboard_session_id == session_id
            and runtime.active_keyboard_component_id == component_id
            and runtime.active_keyboard_state_version == state_version
        )
        if not is_current:
            return
        if len(text) > 20_000:
            await _reset_active_keyboard(
                runtime,
                "too_large",
                expected_session_id=session_id,
            )
            return
        runtime.active_keyboard_value = text
        await _send_active(
            runtime,
            {
                "type": "keyboard_value",
                "session_id": session_id,
                "text": text,
                "source": "desktop",
                "state_version": state_version,
            },
        )
    except asyncio.CancelledError:
        raise
    except Exception:
        if session_id:
            await _reset_active_keyboard(
                runtime,
                "sync_failed",
                expected_session_id=session_id,
            )
    finally:
        if runtime.keyboard_refresh_task is asyncio.current_task():
            runtime.keyboard_refresh_task = None


async def _handle_desktop_keyboard_activity(runtime: Runtime, reason: str) -> None:
    if reason != "text_key":
        await _reset_active_keyboard(runtime, reason)
        return
    if not runtime.active_keyboard_session_id:
        return
    # Invalidate edits created from the phone's previous view immediately.
    # The debounced capture publishes the resulting desktop value at this version.
    runtime.actions.cancel_active_text_edit()  # type: ignore[union-attr]
    runtime.active_keyboard_state_version += 1
    _cancel_keyboard_refresh(runtime)
    runtime.keyboard_refresh_task = asyncio.create_task(_refresh_active_keyboard(runtime))


def _permission(device: Device, permission: Permission) -> bool:
    return permission in device.permissions


async def handle_mobile_message(
    runtime: Runtime,
    websocket: JsonMessageConnection,
    device_id: str,
    message: dict[str, Any],
) -> bool:
    config = runtime.store.config
    device = config.find_device(device_id)
    if not device or not device.enabled:
        await websocket.close(code=4403, reason="Device disabled")
        return True
    kind = str(message.get("type", ""))
    request_id = str(message.get("request_id", "")) or None

    if kind == "client_metrics":
        result = measurement(message)
        if result is not None:
            key = f"{device_id}:{result['source']}:{result['phase']}"
            runtime.native_metrics[key] = {**result, "at": utc_now_iso()}
            while len(runtime.native_metrics) > 32:
                runtime.native_metrics.pop(next(iter(runtime.native_metrics)))
        return False
    if kind == "display_open":
        if not runtime.display_enabled:
            await websocket.send_json({
                "type": "error", "request_id": "display-open",
                "message": "Screen sharing is not included in this edition.",
            })
            return False
        from .display.routes import display_allowed

        if runtime.public_wifi:
            await websocket.send_json({
                "type": "error", "request_id": "display-open",
                "message": "Screen sharing is off on public Wi-Fi.",
            })
            return False
        if not display_allowed(runtime, device_id):
            await websocket.send_json({
                "type": "error", "request_id": "display-open",
                "message": "Allow screen sharing in Devices on your PC.",
            })
            return False
        session = runtime.display_sessions.issue(device_id, 1)
        address = (runtime.connections.metadata or {}).get("local_address") or runtime.preferred_advertise_host
        await websocket.send_json({
            "type": "display_ready", "request_id": "display-open",
            "url": f"{runtime.scheme}://{address}:{runtime.port}/display#session={session.token}",
        })
        return False
    if kind == "heartbeat":
        await websocket.send_json({"type": "heartbeat", "at": utc_now_iso()})
        return False
    if kind == "diagnostic_echo":
        probe_id_raw = message.get("probe_id")
        probe_id = (
            probe_id_raw if isinstance(probe_id_raw, str) and 0 < len(probe_id_raw) <= 120 else None
        )
        client_sent_raw = message.get("client_sent_ns")
        client_sent_ns = (
            client_sent_raw
            if isinstance(client_sent_raw, int)
            and not isinstance(client_sent_raw, bool)
            and 0 <= client_sent_raw <= 2**63 - 1
            else None
        )
        if probe_id is None or client_sent_ns is None:
            await websocket.send_json(
                {
                    "type": "error",
                    "request_id": request_id,
                    "code": "invalid_diagnostic_echo",
                    "message": "Invalid diagnostic request.",
                }
            )
            return False
        server_received_ns = time.monotonic_ns()
        await websocket.send_json(
            {
                "type": "diagnostic_echo",
                "probe_id": probe_id,
                "client_sent_ns": client_sent_ns,
                "server_received_ns": server_received_ns,
                "server_sent_ns": time.monotonic_ns(),
            }
        )
        return False
    if kind == "bootstrap_request":
        await websocket.send_json(
            {
                "type": "bootstrap",
                "bootstrap": build_mobile_payload(runtime, device),
            }
        )
        return False
    if kind == "haptic_test_result":
        result_future = runtime.pending_haptic_tests.get(request_id or "")
        if result_future and not result_future.done():
            result_future.set_result(
                {
                    "supported": bool(message.get("supported")),
                    "accepted": bool(message.get("accepted")),
                    "user_activated": bool(message.get("user_activated")),
                }
            )
        return False
    if kind == "client_suspend":
        await websocket.send_json({"type": "suspended"})
        return True
    if kind == "profile_select":
        profile_id = str(message.get("profile_id", ""))
        if profile_id not in device.allowed_profile_ids:
            await websocket.send_json(
                {
                    "type": "error",
                    "request_id": request_id,
                    "message": "Profile access denied.",
                }
            )
            return False

        def update(candidate: AppConfig) -> None:
            target = candidate.find_device(device.id)
            if target:
                target.active_profile_id = profile_id

        runtime.store.mutate(update)
        await websocket.send_json({"type": "profile_selected", "profile_id": profile_id})
        return False

    if kind == "surface_layout_save":
        if not _permission(device, Permission.ACTION_EXECUTE):
            await websocket.send_json(
                {
                    "type": "error",
                    "request_id": request_id,
                    "message": "Layout permission required.",
                }
            )
            return False
        profile_id = message.get("profile_id")
        workspace_id = message.get("workspace_id")
        expected_revision = message.get("expected_revision")
        raw_placements = message.get("placements")
        current_config = runtime.store.config
        current_device = current_config.find_device(device_id)
        current_revision = (
            build_mobile_payload(runtime, current_device)["revision"]
            if current_device is not None
            else None
        )
        if (
            not isinstance(profile_id, str)
            or not isinstance(workspace_id, str)
            or not isinstance(expected_revision, str)
            or expected_revision != current_revision
            or not isinstance(raw_placements, list)
        ):
            await websocket.send_json(
                {
                    "type": "error",
                    "request_id": request_id,
                    "message": "Layout changed on PC. Reopen the editor.",
                }
            )
            return False
        try:
            requested_layout = WorkspaceLayout.model_validate({"placements": raw_placements})
        except ValueError:
            await websocket.send_json(
                {
                    "type": "error",
                    "request_id": request_id,
                    "message": "Controls overlap or extend beyond the grid.",
                }
            )
            return False

        def save_layout(candidate: AppConfig) -> None:
            target_device = candidate.find_device(device_id)
            if (
                not target_device
                or not target_device.enabled
                or profile_id not in target_device.allowed_profile_ids
            ):
                raise ValueError("Cannot edit this layout.")
            profile = candidate.find_profile(profile_id)
            workspace = (
                next(
                    (item for item in profile.workspaces if item.id == workspace_id),
                    None,
                )
                if profile
                else None
            )
            if workspace is None:
                raise ValueError("Workspace not found.")
            expected_component_ids = {item.id for item in workspace.components}
            received_component_ids = {item.component_id for item in requested_layout.placements}
            if received_component_ids != expected_component_ids:
                raise ValueError("Controls changed. Reopen the editor.")
            components_by_id = {item.id: item for item in workspace.components}
            for placement in requested_layout.placements:
                minimum_width, minimum_height = _MINIMUM_COMPONENT_SPANS[
                    components_by_id[placement.component_id].type
                ]
                if placement.column_span < minimum_width or placement.row_span < minimum_height:
                    raise ValueError("Control is too small.")
            target_device.workspace_layouts[workspace_id] = requested_layout
            candidate.workspace_layouts[workspace_id] = requested_layout

        try:
            runtime.store.mutate(save_layout)
        except ValueError as exc:
            await websocket.send_json(
                {
                    "type": "error",
                    "request_id": request_id,
                    "message": str(exc),
                }
            )
        else:
            await websocket.send_json(
                {
                    "type": "surface_saved",
                    "request_id": request_id,
                    "result": {"status": "ok", "message": "Layout saved."},
                }
            )
        return False

    if kind == "surface_component_create":
        if not _permission(device, Permission.ACTION_EXECUTE):
            await websocket.send_json(
                {
                    "type": "error",
                    "request_id": request_id,
                    "message": "Editing permission required.",
                }
            )
            return False
        profile_id = message.get("profile_id")
        workspace_id = message.get("workspace_id")
        component_type = message.get("component_type")
        label = message.get("label", "")
        action_preset_id = message.get("action_preset_id")
        expected_revision = message.get("expected_revision")
        current_config = runtime.store.config
        current_device = current_config.find_device(device_id)
        current_revision = (
            build_mobile_payload(runtime, current_device)["revision"]
            if current_device is not None
            else None
        )
        if (
            not isinstance(profile_id, str)
            or not isinstance(workspace_id, str)
            or component_type not in _COMPONENT_CREATION_DEFAULTS
            or not isinstance(label, str)
            or len(label.strip()) > 80
            or any(ord(char) < 32 or ord(char) == 127 for char in label)
            or not isinstance(expected_revision, str)
            or expected_revision != current_revision
            or (component_type in _ACTION_COMPONENT_TYPES and not isinstance(action_preset_id, str))
            or (component_type not in _ACTION_COMPONENT_TYPES and action_preset_id is not None)
        ):
            await websocket.send_json(
                {
                    "type": "error",
                    "request_id": request_id,
                    "message": "Check your changes or reload settings.",
                }
            )
            return False

        def create_component(candidate: AppConfig) -> None:
            target_device = candidate.find_device(device_id)
            if (
                not target_device
                or not target_device.enabled
                or profile_id not in target_device.allowed_profile_ids
            ):
                raise ValueError("Cannot edit this profile.")
            profile = candidate.find_profile(profile_id)
            workspace = (
                next(
                    (item for item in profile.workspaces if item.id == workspace_id),
                    None,
                )
                if profile
                else None
            )
            if workspace is None:
                raise ValueError("Workspace not found.")
            if len(workspace.components) >= 200:
                raise ValueError("Limit of 200 controls per workspace.")

            config: dict[str, Any] = {}
            if component_type in _ACTION_COMPONENT_TYPES:
                template_id, template_name, template_action_type = _COMPONENT_ACTION_TEMPLATES[
                    component_type
                ]
                if action_preset_id == template_id:
                    preset = ActionPreset(
                        name=template_name,
                        action_type=template_action_type,
                    )
                    candidate.action_presets.append(preset)
                else:
                    allowed_preset_ids = _preset_ids_for_device(candidate, target_device)
                    preset = next(
                        (
                            item
                            for item in candidate.action_presets
                            if item.id == action_preset_id and item.id in allowed_preset_ids
                        ),
                        None,
                    )
                if preset is None:
                    raise ValueError("This device cannot run that action.")
                if component_type in {"slider", "dial"}:
                    catalog = CATALOG_BY_TYPE.get(preset.action_type)
                    if not catalog or not catalog.get("accepts_value"):
                        raise ValueError(
                            "Select an action that accepts a value."
                        )
                config["action_preset_id"] = preset.id
                if component_type == "button":
                    config["interaction"] = "tap"

            default_label, icon, size = _COMPONENT_CREATION_DEFAULTS[component_type]
            workspace.components.append(
                Component(
                    type=component_type,
                    label=label.strip() or default_label,
                    icon=icon,
                    size=size,
                    config=config,
                )
            )

        try:
            runtime.store.mutate(create_component)
        except ValueError as exc:
            await websocket.send_json(
                {
                    "type": "error",
                    "request_id": request_id,
                    "message": str(exc),
                }
            )
        else:
            await websocket.send_json(
                {
                    "type": "surface_saved",
                    "request_id": request_id,
                    "result": {"status": "ok", "message": "Control added."},
                }
            )
        return False

    if kind in {"surface_component_duplicate", "surface_component_delete"}:
        if not _permission(device, Permission.ACTION_EXECUTE):
            await websocket.send_json(
                {
                    "type": "error",
                    "request_id": request_id,
                    "message": "Editing permission required.",
                }
            )
            return False
        profile_id = message.get("profile_id")
        workspace_id = message.get("workspace_id")
        component_id = message.get("component_id")
        expected_revision = message.get("expected_revision")
        current_config = runtime.store.config
        current_device = current_config.find_device(device_id)
        current_revision = (
            build_mobile_payload(runtime, current_device)["revision"]
            if current_device is not None
            else None
        )
        if (
            not all(
                isinstance(item, str)
                for item in (
                    profile_id,
                    workspace_id,
                    component_id,
                    expected_revision,
                )
            )
            or expected_revision != current_revision
        ):
            await websocket.send_json(
                {
                    "type": "error",
                    "request_id": request_id,
                    "message": "Layout changed on PC. Reopen the editor.",
                }
            )
            return False

        def edit_component(candidate: AppConfig) -> None:
            target_device = candidate.find_device(device_id)
            if (
                not target_device
                or not target_device.enabled
                or profile_id not in target_device.allowed_profile_ids
            ):
                raise ValueError("Cannot edit this profile.")
            profile = candidate.find_profile(profile_id)
            workspace = (
                next(
                    (item for item in profile.workspaces if item.id == workspace_id),
                    None,
                )
                if profile
                else None
            )
            component = (
                next(
                    (item for item in workspace.components if item.id == component_id),
                    None,
                )
                if workspace
                else None
            )
            if workspace is None or component is None:
                raise ValueError("Control not found.")
            if kind == "surface_component_duplicate":
                if len(workspace.components) >= 200:
                    raise ValueError("Limit of 200 controls per workspace.")
                duplicate = component.model_copy(deep=True)
                duplicate.id = new_id("component")
                workspace.components.append(duplicate)
                return

            preset_id = component.config.get("action_preset_id")
            workspace.components = [
                item for item in workspace.components if item.id != component_id
            ]
            if not preset_id:
                return
            still_used = any(
                item.config.get("action_preset_id") == preset_id
                for existing_profile in candidate.profiles
                for existing_workspace in existing_profile.workspaces
                for item in existing_workspace.components
            )
            if not still_used:
                candidate.action_presets = [
                    item for item in candidate.action_presets if item.id != preset_id
                ]

        try:
            runtime.store.mutate(edit_component)
        except ValueError as exc:
            await websocket.send_json(
                {
                    "type": "error",
                    "request_id": request_id,
                    "message": str(exc),
                }
            )
        else:
            duplicated = kind == "surface_component_duplicate"
            await websocket.send_json(
                {
                    "type": "surface_saved",
                    "request_id": request_id,
                    "result": {
                        "status": "ok",
                        "message": "Control duplicated." if duplicated else "Control removed.",
                    },
                }
            )
        return False

    if kind == "surface_create":
        if not _permission(device, Permission.ACTION_EXECUTE):
            await websocket.send_json(
                {"type": "error", "request_id": request_id, "message": "Editing permission required."}
            )
            return False
        structure_type = message.get("structure_type")
        profile_id = message.get("profile_id")
        name = message.get("name")
        expected_revision = message.get("expected_revision")
        current_config = runtime.store.config
        current_device = current_config.find_device(device_id)
        current_revision = (
            build_mobile_payload(runtime, current_device)["revision"]
            if current_device is not None
            else None
        )
        if (
            structure_type not in {"profile", "workspace"}
            or not isinstance(name, str)
            or not 1 <= len(name.strip()) <= 80
            or any(ord(char) < 32 or ord(char) == 127 for char in name)
            or not isinstance(expected_revision, str)
            or expected_revision != current_revision
            or (structure_type == "workspace" and not isinstance(profile_id, str))
        ):
            await websocket.send_json(
                {
                    "type": "error",
                    "request_id": request_id,
                    "message": "Check your changes or reload settings.",
                }
            )
            return False
        created_profile_id = new_id("profile") if structure_type == "profile" else None
        created_workspace_id = new_id("workspace")

        def create_surface(candidate: AppConfig) -> None:
            target_device = candidate.find_device(device_id)
            if not target_device or not target_device.enabled:
                raise ValueError("Editing disabled for this device.")
            if structure_type == "profile":
                profile = Profile(
                    id=created_profile_id,
                    name=name.strip(),
                    workspaces=[Workspace(id=created_workspace_id, name="Quick")],
                )
                candidate.profiles.append(profile)
                target_device.allowed_profile_ids.append(profile.id)
                target_device.active_profile_id = profile.id
                return
            if profile_id not in target_device.allowed_profile_ids:
                raise ValueError("Cannot edit this profile.")
            profile = candidate.find_profile(profile_id)
            if profile is None:
                raise ValueError("Profile not found.")
            profile.workspaces.append(Workspace(id=created_workspace_id, name=name.strip()))

        try:
            runtime.store.mutate(create_surface)
        except ValueError as exc:
            await websocket.send_json(
                {"type": "error", "request_id": request_id, "message": str(exc)}
            )
        else:
            label = "Profile" if structure_type == "profile" else "Workspace"
            await websocket.send_json(
                {
                    "type": "surface_saved",
                    "request_id": request_id,
                    "result": {"status": "ok", "message": f"{label} added."},
                }
            )
        return False

    if kind == "surface_delete":
        if not _permission(device, Permission.ACTION_EXECUTE):
            await websocket.send_json(
                {
                    "type": "error",
                    "request_id": request_id,
                    "message": "Editing permission required.",
                }
            )
            return False
        structure_type = message.get("structure_type")
        profile_id = message.get("profile_id")
        workspace_id = message.get("workspace_id")
        expected_revision = message.get("expected_revision")
        current_config = runtime.store.config
        current_device = current_config.find_device(device_id)
        current_revision = (
            build_mobile_payload(runtime, current_device)["revision"]
            if current_device is not None
            else None
        )
        if (
            structure_type not in {"profile", "workspace"}
            or not isinstance(profile_id, str)
            or not isinstance(expected_revision, str)
            or expected_revision != current_revision
            or (structure_type == "workspace" and not isinstance(workspace_id, str))
        ):
            await websocket.send_json(
                {
                    "type": "error",
                    "request_id": request_id,
                    "message": "Settings changed on PC. Reopen settings.",
                }
            )
            return False

        def delete_surface(candidate: AppConfig) -> None:
            target_device = candidate.find_device(device_id)
            if (
                not target_device
                or not target_device.enabled
                or profile_id not in target_device.allowed_profile_ids
            ):
                raise ValueError("Cannot edit this profile.")
            profile = candidate.find_profile(profile_id)
            if profile is None:
                raise ValueError("Profile not found.")
            if structure_type == "profile":
                if len(candidate.profiles) <= 1:
                    raise ValueError("Keep at least one profile.")
                if any(
                    profile_id in item.allowed_profile_ids and len(item.allowed_profile_ids) <= 1
                    for item in candidate.devices
                ):
                    raise ValueError("Another device needs this profile.")
                candidate.profiles = [item for item in candidate.profiles if item.id != profile_id]
                for registered_device in candidate.devices:
                    registered_device.allowed_profile_ids = [
                        item for item in registered_device.allowed_profile_ids if item != profile_id
                    ]
                    if registered_device.active_profile_id == profile_id:
                        registered_device.active_profile_id = (
                            registered_device.allowed_profile_ids[0]
                            if registered_device.allowed_profile_ids
                            else None
                        )
            else:
                if len(profile.workspaces) <= 1:
                    raise ValueError("Keep at least one workspace.")
                if not any(item.id == workspace_id for item in profile.workspaces):
                    raise ValueError("Workspace not found.")
                profile.workspaces = [
                    item for item in profile.workspaces if item.id != workspace_id
                ]

            used_preset_ids = {
                str(component.config["action_preset_id"])
                for existing_profile in candidate.profiles
                for existing_workspace in existing_profile.workspaces
                for component in existing_workspace.components
                if component.config.get("action_preset_id")
            }
            candidate.action_presets = [
                preset for preset in candidate.action_presets if preset.id in used_preset_ids
            ]

        try:
            runtime.store.mutate(delete_surface)
        except ValueError as exc:
            await websocket.send_json(
                {
                    "type": "error",
                    "request_id": request_id,
                    "message": str(exc),
                }
            )
        else:
            label = "Profile" if structure_type == "profile" else "Workspace"
            await websocket.send_json(
                {
                    "type": "surface_saved",
                    "request_id": request_id,
                    "result": {"status": "ok", "message": f"{label} removed."},
                }
            )
        return False

    if kind == "application_catalog_request":
        if not _permission(device, Permission.ACTION_EXECUTE):
            await websocket.send_json(
                {
                    "type": "error",
                    "request_id": request_id,
                    "message": "App permission required.",
                }
            )
            return False
        query_raw = message.get("query", "")
        if (
            not isinstance(query_raw, str)
            or len(query_raw) > 80
            or any(ord(char) < 32 or ord(char) == 127 for char in query_raw)
        ):
            await websocket.send_json(
                {"type": "error", "request_id": request_id, "message": "Check your search."}
            )
            return False
        query = query_raw.strip().casefold()
        discovered = await asyncio.to_thread(discover_applications)
        applications = [
            item.as_dict()
            for item in discovered
            if (
                1 <= len(item.name.strip()) <= 80
                and len(item.id) <= 2_048
                and len(item.source) <= 80
                and not any(ord(char) < 32 or ord(char) == 127 for char in item.name)
                and (not query or query in f"{item.name} {item.source}".casefold())
            )
        ][:50]
        await websocket.send_json(
            {
                "type": "application_catalog",
                "request_id": request_id,
                "applications": applications,
            }
        )
        return False

    if kind == "surface_add_application":
        if not _permission(device, Permission.ACTION_EXECUTE):
            await websocket.send_json(
                {
                    "type": "error",
                    "request_id": request_id,
                    "message": "App permission required.",
                }
            )
            return False
        profile_id = message.get("profile_id")
        workspace_id = message.get("workspace_id")
        application_id = message.get("application_id")
        expected_revision = message.get("expected_revision")
        current_config = runtime.store.config
        current_device = current_config.find_device(device_id)
        current_revision = (
            build_mobile_payload(runtime, current_device)["revision"]
            if current_device is not None
            else None
        )
        if (
            not isinstance(profile_id, str)
            or not isinstance(workspace_id, str)
            or not isinstance(application_id, str)
            or not isinstance(expected_revision, str)
            or expected_revision != current_revision
        ):
            await websocket.send_json(
                {
                    "type": "error",
                    "request_id": request_id,
                    "message": "Settings changed on PC. Reopen settings.",
                }
            )
            return False
        discovered = await asyncio.to_thread(discover_applications)
        application = next(
            (
                item
                for item in discovered
                if item.id == application_id
                and 1 <= len(item.name.strip()) <= 80
                and len(item.id) <= 2_048
                and not any(ord(char) < 32 or ord(char) == 127 for char in item.name)
            ),
            None,
        )
        if application is None:
            await websocket.send_json(
                {
                    "type": "error",
                    "request_id": request_id,
                    "message": "App not found on PC.",
                }
            )
            return False

        preset_id = new_id("action")
        component_id = new_id("component")

        def add_application(candidate: AppConfig) -> None:
            target_device = candidate.find_device(device_id)
            if (
                not target_device
                or not target_device.enabled
                or profile_id not in target_device.allowed_profile_ids
            ):
                raise ValueError("Cannot edit this profile.")
            profile = candidate.find_profile(profile_id)
            workspace = (
                next(
                    (item for item in profile.workspaces if item.id == workspace_id),
                    None,
                )
                if profile
                else None
            )
            if workspace is None:
                raise ValueError("Workspace not found.")
            for component in workspace.components:
                existing_preset_id = component.config.get("action_preset_id")
                existing_preset = (
                    candidate.find_preset(str(existing_preset_id)) if existing_preset_id else None
                )
                if (
                    existing_preset
                    and existing_preset.action_type == "app.launch"
                    and existing_preset.config.get("application_id") == application.id
                ):
                    raise ValueError("App already in this workspace.")
            name = application.name.strip()
            candidate.action_presets.append(
                ActionPreset(
                    id=preset_id,
                    name=name,
                    action_type="app.launch",
                    config={"application_id": application.id},
                )
            )
            workspace.components.append(
                Component(
                    id=component_id,
                    type="button",
                    label=name,
                    icon="app",
                    size="medium",
                    config={"action_preset_id": preset_id},
                )
            )

        try:
            runtime.store.mutate(add_application)
        except ValueError as exc:
            await websocket.send_json(
                {"type": "error", "request_id": request_id, "message": str(exc)}
            )
        else:
            await websocket.send_json(
                {
                    "type": "surface_saved",
                    "request_id": request_id,
                    "result": {"status": "ok", "message": f"{application.name} added."},
                }
            )
        return False

    if kind in {"surface_add_command", "surface_test_command"}:
        if not _permission(device, Permission.ACTION_EXECUTE):
            await websocket.send_json(
                {
                    "type": "error",
                    "request_id": request_id,
                    "message": "Command permission required.",
                }
            )
            return False
        profile_id = message.get("profile_id")
        workspace_id = message.get("workspace_id")
        name = message.get("name")
        command_config = _mobile_command_config(message)
        expected_revision = message.get("expected_revision")
        current_config = runtime.store.config
        current_device = current_config.find_device(device_id)
        current_revision = (
            build_mobile_payload(runtime, current_device)["revision"]
            if current_device is not None
            else None
        )
        strings = [profile_id, workspace_id, name, expected_revision]
        if (
            not all(isinstance(item, str) for item in strings)
            or not 1 <= len(name.strip()) <= 80
            or any(ord(char) < 32 or ord(char) == 127 for char in name)
            or command_config is None
            or expected_revision != current_revision
        ):
            await websocket.send_json(
                {
                    "type": "error",
                    "request_id": request_id,
                    "message": "Check the command or reload settings.",
                }
            )
            return False

        def command_workspace(candidate: AppConfig) -> Workspace:
            target_device = candidate.find_device(device_id)
            if (
                not target_device
                or not target_device.enabled
                or profile_id not in target_device.allowed_profile_ids
            ):
                raise ValueError("Cannot edit this profile.")
            profile = candidate.find_profile(profile_id)
            workspace = (
                next(
                    (item for item in profile.workspaces if item.id == workspace_id),
                    None,
                )
                if profile
                else None
            )
            if workspace is None:
                raise ValueError("Workspace not found.")
            return workspace

        if kind == "surface_test_command":
            try:
                command_workspace(current_config)
            except ValueError as exc:
                await websocket.send_json(
                    {"type": "error", "request_id": request_id, "message": str(exc)}
                )
                return False
            result = await runtime.actions.execute(  # type: ignore[union-attr]
                ActionPreset(
                    name=name.strip(),
                    action_type="script.run",
                    config=command_config,
                    privileged=False,
                ),
                request_id=request_id,
            )
            await websocket.send_json(
                {"type": "action_result", "result": result.model_dump(mode="json")}
            )
            return False

        preset_id = new_id("action")
        component_id = new_id("component")

        def add_command(candidate: AppConfig) -> None:
            workspace = command_workspace(candidate)
            label = name.strip()
            candidate.action_presets.append(
                ActionPreset(
                    id=preset_id,
                    name=label,
                    action_type="script.run",
                    config=command_config,
                    privileged=False,
                )
            )
            workspace.components.append(
                Component(
                    id=component_id,
                    type="button",
                    label=label,
                    icon="terminal",
                    size="medium",
                    config={"action_preset_id": preset_id},
                )
            )

        try:
            runtime.store.mutate(add_command)
        except ValueError as exc:
            await websocket.send_json(
                {"type": "error", "request_id": request_id, "message": str(exc)}
            )
        else:
            await websocket.send_json(
                {
                    "type": "surface_saved",
                    "request_id": request_id,
                    "result": {"status": "ok", "message": "Command added."},
                }
            )
        return False

    if kind == "surface_remove_button":
        if not _permission(device, Permission.ACTION_EXECUTE):
            await websocket.send_json(
                {
                    "type": "error",
                    "request_id": request_id,
                    "message": "Button editing permission required.",
                }
            )
            return False
        profile_id = message.get("profile_id")
        workspace_id = message.get("workspace_id")
        component_id = message.get("component_id")
        expected_revision = message.get("expected_revision")
        current_config = runtime.store.config
        current_device = current_config.find_device(device_id)
        current_revision = (
            build_mobile_payload(runtime, current_device)["revision"]
            if current_device is not None
            else None
        )
        if (
            not all(
                isinstance(item, str)
                for item in (
                    profile_id,
                    workspace_id,
                    component_id,
                    expected_revision,
                )
            )
            or expected_revision != current_revision
        ):
            await websocket.send_json(
                {
                    "type": "error",
                    "request_id": request_id,
                    "message": "Settings changed on PC. Reopen settings.",
                }
            )
            return False

        def remove_button(candidate: AppConfig) -> None:
            target_device = candidate.find_device(device_id)
            if (
                not target_device
                or not target_device.enabled
                or profile_id not in target_device.allowed_profile_ids
            ):
                raise ValueError("Cannot edit this profile.")
            profile = candidate.find_profile(profile_id)
            workspace = (
                next(
                    (item for item in profile.workspaces if item.id == workspace_id),
                    None,
                )
                if profile
                else None
            )
            component = (
                next(
                    (item for item in workspace.components if item.id == component_id),
                    None,
                )
                if workspace
                else None
            )
            preset_id = component.config.get("action_preset_id") if component else None
            preset = candidate.find_preset(str(preset_id)) if preset_id else None
            if (
                component is None
                or component.type != "button"
                or preset is None
                or preset.action_type not in {"app.launch", "script.run"}
            ):
                raise ValueError("Button not found.")
            workspace.components = [
                item for item in workspace.components if item.id != component_id
            ]
            still_used = any(
                item.config.get("action_preset_id") == preset.id
                for existing_profile in candidate.profiles
                for existing_workspace in existing_profile.workspaces
                for item in existing_workspace.components
            )
            if not still_used:
                candidate.action_presets = [
                    item for item in candidate.action_presets if item.id != preset.id
                ]

        try:
            runtime.store.mutate(remove_button)
        except ValueError as exc:
            await websocket.send_json(
                {"type": "error", "request_id": request_id, "message": str(exc)}
            )
        else:
            await websocket.send_json(
                {
                    "type": "surface_saved",
                    "request_id": request_id,
                    "result": {"status": "ok", "message": "Button removed."},
                }
            )
        return False

    if kind == "surface_rename":
        # Paired devices can edit display names only, within their assigned profiles.
        # Never accept executable actions, permissions or arbitrary config here.
        profile_id = message.get("profile_id")
        workspace_id = message.get("workspace_id")
        name = message.get("name")
        expected_name = message.get("expected_name")

        def rename_surface(candidate: AppConfig) -> None:
            current_device = candidate.find_device(device_id)
            if (
                not current_device
                or not current_device.enabled
                or not isinstance(profile_id, str)
                or profile_id not in current_device.allowed_profile_ids
            ):
                raise ValueError("Cannot edit this profile.")
            if (
                not isinstance(name, str)
                or not 1 <= len(name.strip()) <= 80
                or any(ord(char) < 32 or ord(char) == 127 for char in name)
                or not isinstance(expected_name, str)
                or (workspace_id is not None and not isinstance(workspace_id, str))
            ):
                raise ValueError("Use 1 to 80 characters.")
            profile = candidate.find_profile(profile_id)
            target = profile
            if profile and workspace_id is not None:
                target = next(
                    (item for item in profile.workspaces if item.id == workspace_id), None
                )
            if target is None:
                raise ValueError("Item not found.")
            if target.name != expected_name:
                raise ValueError("Name changed on PC. Reopen settings.")
            target.name = name.strip()

        try:
            runtime.store.mutate(rename_surface)
        except ValueError as exc:
            await websocket.send_json(
                {"type": "error", "request_id": request_id, "message": str(exc)}
            )
        else:
            await websocket.send_json(
                {
                    "type": "surface_saved",
                    "request_id": request_id,
                    "result": {"status": "ok", "message": "Saved."},
                }
            )
        return False

    if kind == "action":
        if not _permission(device, Permission.ACTION_EXECUTE):
            await websocket.send_json(
                {
                    "type": "error",
                    "request_id": request_id,
                    "message": "Action permission required.",
                }
            )
            return False
        preset_id = str(message.get("preset_id", ""))
        if preset_id.startswith("app:"):
            preset = shortcuts.app_preset(runtime, config, device, preset_id)
        elif preset_id in _preset_ids_for_device(config, device):
            preset = config.find_preset(preset_id)
        else:
            await websocket.send_json(
                {
                    "type": "error",
                    "request_id": request_id,
                    "message": "Action not assigned to this device.",
                }
            )
            return False
        if not preset:
            await websocket.send_json(
                {
                    "type": "error",
                    "request_id": request_id,
                    "message": "Action not found.",
                }
            )
            return False
        value_raw = message.get("value")
        value = (
            float(value_raw)
            if isinstance(value_raw, (int, float)) and math.isfinite(value_raw)
            else None
        )
        variables = message.get("variables") if isinstance(message.get("variables"), dict) else {}
        result = await runtime.actions.execute(
            preset, request_id=request_id, value=value, variables=variables
        )  # type: ignore[union-attr]
        await websocket.send_json(
            {"type": "action_result", "result": result.model_dump(mode="json")}
        )
        return False

    if kind == "keyboard_activate":
        if not _permission(device, Permission.INPUT_KEYBOARD):
            await websocket.send_json(
                {
                    "type": "error",
                    "request_id": request_id,
                    "message": "Keyboard permission required.",
                }
            )
            return False
        if not _permission(device, Permission.CLIPBOARD_READ):
            await websocket.send_json(
                {
                    "type": "error",
                    "request_id": request_id,
                    "message": "Clipboard read permission required to sync text.",
                }
            )
            return False
        if not _permission(device, Permission.CLIPBOARD_WRITE):
            await websocket.send_json(
                {
                    "type": "error",
                    "request_id": request_id,
                    "message": "Clipboard write permission required to sync text.",
                }
            )
            return False
        if not runtime.capabilities.get("keyboard_input", {}).get("supported"):
            await websocket.send_json(
                {
                    "type": "error",
                    "request_id": request_id,
                    "message": "Keyboard unavailable on this PC.",
                }
            )
            return False
        if not runtime.capabilities.get("clipboard", {}).get("supported"):
            reason = (
                runtime.capabilities.get("clipboard", {}).get("reason")
                or "Clipboard unavailable on this PC."
            )
            await websocket.send_json(
                {
                    "type": "error",
                    "request_id": request_id,
                    "message": f"Cannot sync text: {reason}",
                }
            )
            return False
        component_id = str(message.get("component_id", ""))
        component = _component_for_device(config, device, component_id)
        if not component or component.type != "keyboard":
            await websocket.send_json(
                {
                    "type": "error",
                    "request_id": request_id,
                    "message": "Keyboard not assigned to this device.",
                }
            )
            return False
        session_id = str(message.get("session_id", ""))[:120]
        if not session_id:
            await websocket.send_json(
                {
                    "type": "error",
                    "request_id": request_id,
                    "message": "No active keyboard session.",
                }
            )
            return False
        runtime.active_keyboard_session_id = session_id
        runtime.active_keyboard_component_id = component.id
        runtime.active_keyboard_state_version = 0
        runtime.active_keyboard_value = None
        protocol_raw = message.get("keyboard_sync_protocol")
        runtime.active_keyboard_protocol = (
            KEYBOARD_SYNC_PROTOCOL_VERSION
            if isinstance(protocol_raw, int)
            and not isinstance(protocol_raw, bool)
            and protocol_raw >= KEYBOARD_SYNC_PROTOCOL_VERSION
            else 1
        )
        runtime.actions.cancel_active_text_edit()  # type: ignore[union-attr]
        _cancel_keyboard_refresh(runtime)
        activation_version = runtime.active_keyboard_state_version
        try:
            text = await asyncio.wait_for(
                runtime.actions.capture_active_text(),  # type: ignore[union-attr]
                timeout=KEYBOARD_CAPTURE_TIMEOUT_SECONDS,
            )
            if len(text) > 20_000:
                raise RuntimeError("Cannot sync text over 20,000 characters.")
            if (
                runtime.active_keyboard_session_id == session_id
                and runtime.active_keyboard_state_version == activation_version
            ):
                runtime.active_keyboard_value = text
                await _send_active(
                    runtime,
                    {
                        "type": "keyboard_value",
                        "request_id": request_id,
                        "session_id": session_id,
                        "text": text,
                        "source": "activation",
                        "state_version": activation_version,
                    },
                )
        except Exception as exc:
            if runtime.active_keyboard_session_id == session_id:
                runtime.active_keyboard_session_id = None
                runtime.active_keyboard_component_id = None
                runtime.active_keyboard_state_version = 0
                runtime.active_keyboard_value = None
                runtime.active_keyboard_protocol = KEYBOARD_SYNC_PROTOCOL_VERSION
            await websocket.send_json(
                {
                    "type": "error",
                    "request_id": request_id,
                    "message": f"Cannot sync text: {exc}",
                }
            )
        return False

    if kind == "keyboard_deactivate":
        session_id = str(message.get("session_id", ""))
        if runtime.active_keyboard_session_id == session_id:
            _cancel_keyboard_refresh(runtime)
            runtime.active_keyboard_session_id = None
            runtime.active_keyboard_component_id = None
            runtime.active_keyboard_state_version = 0
            runtime.active_keyboard_value = None
            runtime.active_keyboard_protocol = KEYBOARD_SYNC_PROTOCOL_VERSION
            runtime.actions.cancel_active_text_edit()  # type: ignore[union-attr]
        return False

    if kind == "keyboard_edit":
        if not _permission(device, Permission.INPUT_KEYBOARD):
            await websocket.send_json(
                {
                    "type": "error",
                    "request_id": request_id,
                    "message": "Keyboard permission required.",
                }
            )
            return False
        if not _permission(device, Permission.CLIPBOARD_WRITE):
            await websocket.send_json(
                {
                    "type": "error",
                    "request_id": request_id,
                    "message": "Clipboard write permission required.",
                }
            )
            return False
        if not runtime.capabilities.get("keyboard_input", {}).get("supported"):
            await websocket.send_json(
                {
                    "type": "error",
                    "request_id": request_id,
                    "message": "Keyboard unavailable on this PC.",
                }
            )
            return False
        component_id = str(message.get("component_id", ""))
        component = _component_for_device(config, device, component_id)
        if not component or component.type != "keyboard":
            await websocket.send_json(
                {
                    "type": "error",
                    "request_id": request_id,
                    "message": "Keyboard not assigned to this device.",
                }
            )
            return False
        session_id = str(message.get("session_id", ""))
        if (
            runtime.active_keyboard_session_id != session_id
            or runtime.active_keyboard_component_id != component.id
        ):
            await websocket.send_json(
                {"type": "keyboard_reset", "session_id": session_id, "reason": "inactive"}
            )
            return False
        delete_raw = message.get("delete_before", 0)
        text_raw = message.get("text", "")
        if (
            not isinstance(delete_raw, int)
            or isinstance(delete_raw, bool)
            or not 0 <= delete_raw <= 20_000
            or not isinstance(text_raw, str)
            or len(text_raw) > 20_000
        ):
            await _reset_active_keyboard(
                runtime,
                "invalid_edit",
                expected_session_id=session_id,
            )
            return False
        delete_before = delete_raw
        text = text_raw
        if runtime.active_keyboard_protocol < KEYBOARD_SYNC_PROTOCOL_VERSION:
            if delete_before or text:
                try:
                    await runtime.actions.edit_active_text(delete_before, text)  # type: ignore[union-attr]
                except Exception as exc:
                    await _reset_active_keyboard(
                        runtime,
                        "edit_failed",
                        expected_session_id=session_id,
                    )
                    await websocket.send_json(
                        {
                            "type": "error",
                            "request_id": request_id,
                            "message": f"Could not send text: {exc}",
                        }
                    )
            return False
        retained_text = message.get("retained_text")
        removed_text = message.get("removed_text")
        base_version_raw = message.get("base_state_version")
        next_version_raw = message.get("state_version")
        if (
            not isinstance(retained_text, str)
            or not isinstance(removed_text, str)
            or len(retained_text) + len(text) > 20_000
            or runtime.active_keyboard_value != retained_text + removed_text
        ):
            await _reset_active_keyboard(
                runtime,
                "invalid_edit",
                expected_session_id=session_id,
            )
            return False
        if (
            not isinstance(base_version_raw, int)
            or isinstance(base_version_raw, bool)
            or not isinstance(next_version_raw, int)
            or isinstance(next_version_raw, bool)
            or base_version_raw < 0
            or next_version_raw != base_version_raw + 1
            or base_version_raw != runtime.active_keyboard_state_version
        ):
            await _reset_active_keyboard(
                runtime,
                "conflict",
                expected_session_id=session_id,
            )
            return False
        runtime.active_keyboard_state_version = next_version_raw
        if delete_before or text:
            try:
                if delete_before:
                    await runtime.actions.replace_active_text(  # type: ignore[union-attr]
                        retained_text + text
                    )
                else:
                    await runtime.actions.edit_active_text(0, text)  # type: ignore[union-attr]
            except Exception as exc:
                await _reset_active_keyboard(
                    runtime,
                    "edit_failed",
                    expected_session_id=session_id,
                )
                await websocket.send_json(
                    {
                        "type": "error",
                        "request_id": request_id,
                        "message": f"Could not send text: {exc}",
                    }
                )
                return False
        if (
            runtime.active_keyboard_session_id == session_id
            and runtime.active_keyboard_state_version == next_version_raw
        ):
            runtime.active_keyboard_value = retained_text + text
        if runtime.active_keyboard_session_id == session_id:
            await _send_active(
                runtime,
                {
                    "type": "keyboard_edit_applied",
                    "request_id": request_id,
                    "session_id": session_id,
                    "state_version": next_version_raw,
                },
            )
        return False

    if kind.startswith("pointer_") or kind in {"scroll", "zoom"}:
        if not _permission(device, Permission.INPUT_POINTER):
            return False
        if not runtime.capabilities.get("pointer_input", {}).get("supported"):
            return False
        if kind == "pointer_move":
            dx = _bounded_float(message.get("dx"), 0.0, -120.0, 120.0)
            dy = _bounded_float(message.get("dy"), 0.0, -120.0, 120.0)
            sensitivity = _bounded_float(message.get("sensitivity"), 1.0, 0.1, 4.0)
            acceleration = _bounded_float(message.get("acceleration"), 0.15, 0.0, 1.5)
            _move_pointer(
                runtime,
                dx,
                dy,
                sensitivity=sensitivity,
                acceleration=acceleration,
            )
        elif kind == "pointer_click":
            button = str(message.get("button", "left"))
            if button in {"left", "right", "middle"}:
                runtime.input_backend.click(button)  # type: ignore[union-attr]
        elif kind == "pointer_down":
            button = str(message.get("button", "left"))
            if button in {"left", "right", "middle"}:
                runtime.input_backend.button_down(button)  # type: ignore[union-attr]
        elif kind == "pointer_up":
            button = str(message.get("button", "left"))
            if button in {"left", "right", "middle"}:
                runtime.input_backend.button_up(button)  # type: ignore[union-attr]
        elif kind == "scroll":
            dx = _bounded_float(message.get("dx"), 0.0, -20.0, 20.0)
            dy = _bounded_float(message.get("dy"), 0.0, -20.0, 20.0)
            runtime.input_backend.scroll(dx, dy)  # type: ignore[union-attr]
        elif kind == "zoom":
            raw_steps = message.get("steps")
            if isinstance(raw_steps, int) and not isinstance(raw_steps, bool):
                steps = max(-4, min(4, raw_steps))
                if steps:
                    runtime.input_backend.zoom(steps)  # type: ignore[union-attr]
        return False

    if kind == "copy_selection":
        if not _can_copy_selection(runtime, device):
            await websocket.send_json({
                "type": "error", "request_id": request_id,
                "message": "Copy is unavailable. Check keyboard and clipboard permissions on the PC.",
            })
            return False
        try:
            await runtime.actions.copy_selection()  # type: ignore[union-attr]
        except Exception:
            await websocket.send_json({
                "type": "error", "request_id": request_id,
                "message": "Could not send Copy to the PC.",
            })
        else:
            await websocket.send_json({"type": "copy_sent", "request_id": request_id})
        return False

    if kind == "clipboard_get":
        if not _permission(device, Permission.CLIPBOARD_READ):
            await websocket.send_json(
                {
                    "type": "error",
                    "request_id": request_id,
                    "message": "Clipboard read permission required.",
                }
            )
            return False
        try:
            text = runtime.actions.get_pc_clipboard()  # type: ignore[union-attr]
            await websocket.send_json(
                {"type": "clipboard_value", "request_id": request_id, "text": text[:1_000_000]}
            )
        except Exception as exc:
            await websocket.send_json(
                {
                    "type": "error",
                    "request_id": request_id,
                    "message": f"Could not read clipboard: {exc}",
                }
            )
        return False

    if kind == "clipboard_set":
        if not _permission(device, Permission.CLIPBOARD_WRITE):
            await websocket.send_json(
                {
                    "type": "error",
                    "request_id": request_id,
                    "message": "Clipboard write permission required.",
                }
            )
            return False
        text = str(message.get("text", ""))[:1_000_000]
        try:
            runtime.actions.set_pc_clipboard(text)  # type: ignore[union-attr]
            await websocket.send_json(
                {
                    "type": "action_result",
                    "result": {
                        "request_id": request_id,
                        "status": "ok",
                        "message": "Sent to PC clipboard.",
                        "state": {},
                        "state_quality": "observed",
                        "question": None,
                    },
                }
            )
        except Exception as exc:
            await websocket.send_json(
                {
                    "type": "error",
                    "request_id": request_id,
                    "message": f"Could not write to clipboard: {exc}",
                }
            )
        return False

    if kind in {"joystick", "sensor"}:
        permission = Permission.JOYSTICK_STREAM if kind == "joystick" else Permission.SENSOR_STREAM
        if not _permission(device, permission):
            return False
        component_id = str(message.get("component_id", ""))
        component = _component_for_device(config, device, component_id)
        if not component or component.type != kind:
            return False
        payload = message.get("payload") if isinstance(message.get("payload"), dict) else {}
        if kind == "joystick":
            clean_payload = {
                "x": _bounded_float(payload.get("x"), 0.0, -1.0, 1.0),
                "y": _bounded_float(payload.get("y"), 0.0, -1.0, 1.0),
            }
        else:
            clean_payload = {
                str(k): float(v)
                for k, v in payload.items()
                if isinstance(v, (int, float)) and math.isfinite(v)
            }
        now = asyncio.get_running_loop().time()
        rate_hz = _bounded_float(component.config.get("rate_hz"), 30.0, 1.0, 60.0)
        key = (device.id, component.id)
        joystick_neutral = (
            kind == "joystick" and clean_payload["x"] == 0 and clean_payload["y"] == 0
        )
        if not joystick_neutral and now - runtime.stream_last_seen.get(key, 0.0) < 1.0 / rate_hz:
            return False
        runtime.stream_last_seen[key] = now
        runtime.latest_stream_state[component.id] = {
            "type": kind,
            "payload": clean_payload,
            "at": utc_now_iso(),
        }
        if kind == "joystick" and component.config.get("output", "pointer") == "pointer":
            if not _permission(device, Permission.INPUT_POINTER):
                return False
            if not runtime.capabilities.get("pointer_input", {}).get("supported"):
                return False
            x = clean_payload["x"]
            y = clean_payload["y"]
            magnitude = math.hypot(x, y)
            if magnitude > 1:
                x /= magnitude
                y /= magnitude
                magnitude = 1
            if magnitude > 0:
                speed = _bounded_float(component.config.get("pointer_speed"), 600.0, 50.0, 2500.0)
                curve = _bounded_float(component.config.get("pointer_curve"), 1.4, 0.5, 3.0)
                distance = speed * magnitude**curve / rate_hz
                _move_pointer(
                    runtime,
                    x / magnitude * distance,
                    -y / magnitude * distance,
                    acceleration=0,
                )
            return False
        preset_id = component.config.get("action_preset_id")
        if preset_id and preset_id in _preset_ids_for_device(config, device):
            preset = config.find_preset(str(preset_id))
            if preset:
                variables = dict(clean_payload)
                variables["json"] = json.dumps(clean_payload, separators=(",", ":"))
                # Continuous process spawning is intentionally capped to 10 Hz.
                if (
                    now - runtime.stream_last_seen.get((device.id, f"action:{component.id}"), 0.0)
                    >= 0.1
                ):
                    runtime.stream_last_seen[(device.id, f"action:{component.id}")] = now
                    await runtime.actions.execute(preset, variables=variables)  # type: ignore[union-attr]
        return False

    return False
