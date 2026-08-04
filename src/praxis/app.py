from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import json
import math
import os
import re
import secrets
import subprocess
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
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.middleware.gzip import GZipMiddleware

from . import __version__
from .actions import ActionRunner
from .applications import discover_applications
from .capabilities import detect_capabilities
from .catalog import ACTION_CATALOG, CATALOG_BY_TYPE
from .config_store import ConfigStore
from .input_backend import InputBackend, MockInputBackend, PynputInputBackend
from .local_assets import asset_payload, ensure_local_asset_directories, resolve_icon
from .mdns import MdnsAdvertiser, MdnsStatus
from .models import (
    AppConfig,
    Device,
    PairRequest,
    Permission,
    ResumeRequest,
    SessionResponse,
    utc_now_iso,
)
from .network import (
    choose_advertise_host,
    discover_ipv4_addresses,
    pairing_ipv4_addresses,
)
from .platform_paths import PathOpenUnavailableError, open_path
from .security import (
    PairTokenManager,
    Session,
    SessionManager,
    hash_secret,
    path_is_within,
    verify_secret,
)

STATIC_DIR = Path(__file__).parent / "static"
TEMPLATE_DIR = Path(__file__).parent / "templates"
PROJECT_DIR = Path(__file__).resolve().parents[2]
SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._()\-\u3000-\u9fff]+")
RELOAD_RESUME_WINDOW = timedelta(hours=1)
PAIRING_QR_TTL_SECONDS = 600
PAIRING_SCAN_GRACE_SECONDS = 600
ADMIN_TOKEN_HEADER = "X-Praxis-Admin-Token"
KEYBOARD_DESKTOP_SYNC_DEBOUNCE_SECONDS = 0.18
KEYBOARD_CAPTURE_TIMEOUT_SECONDS = 4.0
KEYBOARD_SYNC_PROTOCOL_VERSION = 2
LifecycleAction = Literal["restart", "shutdown"]
LifecycleHandler = Callable[[LifecycleAction], None]


def build_identifier(project_dir: Path = PROJECT_DIR) -> str:
    override = os.environ.get("PRAXIS_BUILD_ID", "").strip()
    if override:
        return override[:80]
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
                    "--untracked-files=no",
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
            return f"{revision}+dirty" if dirty.stdout.strip() else revision
    except (OSError, subprocess.SubprocessError):
        pass

    digest = hashlib.sha256()
    package_dir = Path(__file__).parent
    for path in sorted(package_dir.rglob("*")):
        if path.is_file() and path.suffix.lower() in {".py", ".css", ".html", ".js", ".json"}:
            try:
                digest.update(str(path.relative_to(package_dir)).encode("utf-8"))
                digest.update(path.read_bytes())
            except OSError:
                continue
    return digest.hexdigest()[:12] or "unknown"


@dataclass
class Runtime:
    store: ConfigStore
    project_dir: Path
    advertise_host: str
    port: int
    scheme: str
    bind_host: str = "0.0.0.0"
    testing: bool = False
    mock_input: bool = False
    admin_token: str = field(default_factory=lambda: secrets.token_urlsafe(32))
    pair_tokens: PairTokenManager = field(
        default_factory=lambda: PairTokenManager(PAIRING_SCAN_GRACE_SECONDS)
    )
    sessions: SessionManager = field(default_factory=SessionManager)
    capabilities: dict[str, dict[str, Any]] = field(default_factory=dict)
    input_backend: InputBackend | None = None
    actions: ActionRunner | None = None
    active_device_id: str | None = None
    active_socket: WebSocket | None = None
    active_connection: dict[str, Any] | None = None
    active_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    active_send_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    pending_haptic_tests: dict[str, asyncio.Future[dict[str, Any]]] = field(default_factory=dict)
    stream_last_seen: dict[tuple[str, str], float] = field(default_factory=dict)
    latest_stream_state: dict[str, Any] = field(default_factory=dict)
    mdns_advertiser: MdnsAdvertiser | None = None
    mdns_status: MdnsStatus | None = None
    applications: list[dict[str, str]] = field(default_factory=list)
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

    async def disconnect_active(self, code: int = 4000, reason: str = "PCから切断されました") -> None:
        async with self.active_lock:
            socket = self.active_socket
            self.active_socket = None
            self.active_device_id = None
            self.active_connection = None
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
        if socket:
            try:
                await socket.close(code=code, reason=reason)
            except Exception:
                pass
        if self.input_backend:
            self.input_backend.release_all()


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
    if route and not route.route_preferred and route.conflicting_interfaces:
        reply_route = next(
            (
                item
                for item in discovered_addresses
                if item.network == route.network and item.route_preferred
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
        item.address.lower()
        for item in pairing_ipv4_addresses(discover_ipv4_addresses())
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
    raise OSError("安全な保存ファイル名を確保できませんでした。")


def _bearer_token(authorization: str | None) -> str | None:
    if not authorization:
        return None
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token:
        return None
    return token.strip()


def _device_profiles(config: AppConfig, device: Device) -> list[dict[str, Any]]:
    allowed = set(device.allowed_profile_ids)
    profiles = [profile for profile in config.profiles if profile.id in allowed]
    return [profile.model_dump(mode="json") for profile in profiles]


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


def _pair_qr_data_url(url: str) -> str:
    image = qrcode.make(url)
    output = io.BytesIO()
    image.save(output, format="PNG")
    encoded = base64.b64encode(output.getvalue()).decode("ascii")
    return f"data:image/png;base64,{encoded}"


class PairingRequest(BaseModel):
    advertise_host: str | None = None


class ProfileSelection(BaseModel):
    profile_id: str


class ConfigEnvelope(BaseModel):
    config: AppConfig


class DisconnectRequest(BaseModel):
    device_id: str | None = None


class LifecycleRequest(BaseModel):
    action: LifecycleAction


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
    enable_mdns: bool = True,
    lifecycle_handler: LifecycleHandler | None = None,
    build_id: str | None = None,
) -> FastAPI:
    store = ConfigStore(data_dir)
    resolved_project_dir = Path(project_dir or PROJECT_DIR).resolve()
    ensure_local_asset_directories()
    discovered_addresses = discover_ipv4_addresses()
    pairing_addresses = pairing_ipv4_addresses(discovered_addresses)
    available_hosts = {item.address for item in pairing_addresses}
    stable_hosts = (
        {f"{store.config.server.local_hostname}.local"}
        if enable_mdns
        else set()
    )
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
                "reason": f"入力バックエンドを初期化できません: {exc}",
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
        bind_host=bind_host,
        testing=testing,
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
        transfer_base_dir=resolved_project_dir,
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

        def desktop_activity(reason: str) -> None:
            loop = runtime.event_loop
            if loop and not loop.is_closed():
                loop.call_soon_threadsafe(
                    lambda: asyncio.create_task(
                        _handle_desktop_keyboard_activity(runtime, reason)
                    )
                )

        runtime.input_backend.start_activity_monitor(desktop_activity)  # type: ignore[union-attr]
        if runtime.mdns_advertiser:
            runtime.mdns_status = await asyncio.to_thread(runtime.mdns_advertiser.start)
        try:
            yield
        finally:
            runtime.input_backend.stop_activity_monitor()  # type: ignore[union-attr]
            runtime.event_loop = None
            await runtime.disconnect_active(code=1001, reason="Server shutdown")
            if runtime.actions:
                runtime.actions.stop()
            if runtime.mdns_advertiser:
                await asyncio.to_thread(runtime.mdns_advertiser.stop)

    app = FastAPI(title="Praxis", version=__version__, lifespan=lifespan)
    app.state.runtime = runtime
    app.add_middleware(GZipMiddleware, minimum_size=500, compresslevel=5)

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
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
            or request.url.path in {
                "/",
                "/pair",
                "/pair/start",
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
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="PCのlocalhostからのみ利用できます。")
        if not _admin_host_is_allowed(request, runtime.testing):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="管理画面のHostが許可されていません。")
        if not _admin_origin_is_allowed(request):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="異なるWebサイトからの管理操作は許可されていません。")
        if request.url.path.startswith("/api/admin/"):
            supplied_token = request.headers.get(ADMIN_TOKEN_HEADER, "")
            if not secrets.compare_digest(supplied_token, runtime.admin_token):
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="管理APIトークンが無効です。")

    async def require_session(authorization: str | None = Header(default=None)) -> tuple[Session, Device]:
        token = _bearer_token(authorization)
        session = runtime.sessions.get(token)
        if not session:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="セッションが無効です。")
        config = runtime.store.config
        device = config.find_device(session.device_id)
        if not device or not device.enabled:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="端末が無効です。")
        return session, device

    @app.get("/", response_class=HTMLResponse)
    async def pairing_required_page() -> HTMLResponse:
        return HTMLResponse(
            (TEMPLATE_DIR / "pair_required.html").read_text(encoding="utf-8"),
            status_code=status.HTTP_401_UNAUTHORIZED,
        )

    @app.get("/pair", response_class=HTMLResponse)
    async def mobile_page(t: str | None = None) -> HTMLResponse:
        if not t or not runtime.pair_tokens.reserve(t, PAIRING_SCAN_GRACE_SECONDS):
            return HTMLResponse(
                (TEMPLATE_DIR / "pair_required.html").read_text(encoding="utf-8"),
                status_code=status.HTTP_401_UNAUTHORIZED,
            )
        return HTMLResponse((TEMPLATE_DIR / "mobile.html").read_text(encoding="utf-8"))

    @app.get("/mobile", response_class=HTMLResponse)
    async def remembered_mobile_page() -> HTMLResponse:
        return HTMLResponse((TEMPLATE_DIR / "mobile.html").read_text(encoding="utf-8"))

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
        return HTMLResponse(page.replace("{{ADMIN_TOKEN}}", escape(runtime.admin_token, quote=True)))

    @app.get("/manifest.webmanifest")
    async def manifest() -> FileResponse:
        return FileResponse(STATIC_DIR / "manifest.webmanifest", media_type="application/manifest+json")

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
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="アイコンがありません。")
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
            "name": runtime.store.config.server.display_name,
            "version": runtime.version,
            "build_id": runtime.build_id,
            "instance_id": runtime.instance_id,
            "secure_context_recommended": True,
        }

    @app.post("/api/pair", response_model=SessionResponse)
    async def pair_device(payload: PairRequest) -> SessionResponse:
        if not runtime.pair_tokens.consume(payload.pair_token):
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="QRコードが無効または期限切れです。")
        device_secret = secrets.token_urlsafe(40)
        config = runtime.store.config
        profile_ids = [profile.id for profile in config.profiles]
        device = Device(
            name=payload.device_name.strip()[:80] or "Mobile device",
            platform=payload.platform.strip()[:80],
            user_agent=payload.user_agent[:500],
            secret_hash=hash_secret(device_secret),
            allowed_profile_ids=profile_ids,
            active_profile_id=profile_ids[0] if profile_ids else None,
        )

        def add_device(candidate: AppConfig) -> None:
            candidate.devices.append(device)

        runtime.store.mutate(add_device)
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
        if not device or not device.enabled or not verify_secret(payload.device_secret, device.secret_hash):
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="記憶済み端末を確認できません。")
        if payload.pair_token:
            if not runtime.pair_tokens.consume(payload.pair_token):
                raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="QRコードが無効または期限切れです。")
        elif not _within_reload_resume_window(device):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="QR認証から1時間を超えています。新しいQRコードを読み取ってください。",
            )

        def update(candidate: AppConfig) -> None:
            target = candidate.find_device(device.id)
            if target:
                target.last_seen_at = utc_now_iso()

        runtime.store.mutate(update)
        session = runtime.sessions.issue(device.id, runtime.store.config.server.session_ttl_hours)
        return SessionResponse(
            device_id=device.id,
            session_token=session.token,
            expires_at=_iso(session.expires_at),
            bootstrap=build_mobile_payload(runtime, device),
        )

    @app.get("/api/mobile/bootstrap")
    async def mobile_bootstrap(auth: tuple[Session, Device] = Depends(require_session)) -> dict[str, Any]:
        _session, device = auth
        return build_mobile_payload(runtime, device)

    @app.post("/api/mobile/profile")
    async def select_profile(
        payload: ProfileSelection,
        auth: tuple[Session, Device] = Depends(require_session),
    ) -> dict[str, str]:
        _session, device = auth
        if payload.profile_id not in device.allowed_profile_ids:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="このプロファイルは許可されていません。")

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
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="ファイル送信権限がありません。")
        if runtime.active_device_id not in {None, device.id}:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="別の端末が接続中です。")
        config = runtime.store.config
        try:
            transfer_dir = _transfer_directory(runtime)
        except OSError as exc:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"PCの受け渡しフォルダを作成できません: {exc.strerror or exc}",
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
                        raise HTTPException(status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail="ファイルが上限を超えています。")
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
                detail="PCへファイルを安全に保存できませんでした。",
            ) from exc
        assert target is not None
        return {
            "status": "ok",
            "name": target.name,
            "size": written,
            "saved_to": transfer_dir.name or "受け渡しフォルダ",
        }

    @app.get("/api/mobile/files")
    async def list_files(auth: tuple[Session, Device] = Depends(require_session)) -> dict[str, Any]:
        _session, device = auth
        if Permission.FILE_DOWNLOAD not in device.permissions:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="ファイル取得権限がありません。")
        transfer_dir = _transfer_directory(runtime)
        files = []
        for path in transfer_dir.iterdir():
            try:
                if path.is_file():
                    file_stat = path.stat()
                    files.append(
                        {"name": path.name, "size": file_stat.st_size, "modified": file_stat.st_mtime}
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
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="ファイル取得権限がありません。")
        transfer_dir = _transfer_directory(runtime)
        path = transfer_dir / _safe_filename(filename)
        if not path_is_within(path, transfer_dir) or not path.is_file():
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="ファイルがありません。")
        return FileResponse(path, filename=path.name)

    @app.get("/api/admin/state", dependencies=[Depends(require_admin)])
    async def admin_state() -> dict[str, Any]:
        return build_admin_payload(runtime)

    @app.get("/api/admin/applications", dependencies=[Depends(require_admin)])
    async def admin_applications() -> dict[str, Any]:
        runtime.applications = [item.as_dict() for item in discover_applications()]
        return {"applications": runtime.applications}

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
                "message": f"Shareフォルダを開けませんでした: {exc}",
            }
        return {
            "status": "ok",
            "path": str(transfer_dir),
            "message": "Shareフォルダを開きました。",
        }

    @app.put("/api/admin/config", dependencies=[Depends(require_admin)])
    async def replace_config(payload: ConfigEnvelope) -> dict[str, Any]:
        runtime.store.replace(payload.config)
        active_device = (
            runtime.store.config.find_device(runtime.active_device_id)
            if runtime.active_device_id
            else None
        )
        if runtime.active_device_id and (not active_device or not active_device.enabled):
            await runtime.disconnect_active(code=4000, reason="端末設定が無効化されました")
        else:
            await _send_active(runtime, {"type": "config_changed"})
        return build_admin_payload(runtime)

    @app.post("/api/admin/pairing", dependencies=[Depends(require_admin)])
    async def create_pairing(payload: PairingRequest) -> dict[str, Any]:
        host = payload.advertise_host or runtime.preferred_advertise_host
        available = {
            item.address
            for item in pairing_ipv4_addresses(discover_ipv4_addresses())
        }
        if runtime.mdns_status and runtime.mdns_status.supported:
            available.add(runtime.mdns_status.hostname)
        if host not in available and not runtime.testing:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="現在利用できない接続経路です。LANまたはTailscaleの接続を確認してください。",
            )
        if payload.advertise_host and runtime.store.config.server.preferred_advertise_host != host:
            runtime.store.mutate(
                lambda config: setattr(config.server, "preferred_advertise_host", host)
            )
        token = runtime.pair_tokens.current() or runtime.pair_tokens.issue(
            PAIRING_QR_TTL_SECONDS
        )
        url = f"{runtime.scheme}://{host}:{runtime.port}/pair?t={token.value}"
        return {"url": url, "expires_at": _iso(token.expires_at), "qr_data_url": _pair_qr_data_url(url)}

    @app.post("/api/admin/disconnect", dependencies=[Depends(require_admin)])
    async def admin_disconnect(payload: DisconnectRequest) -> dict[str, str]:
        if payload.device_id and runtime.active_device_id not in {None, payload.device_id}:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="指定端末は接続中ではありません。")
        await runtime.disconnect_active()
        return {"status": "ok"}

    @app.post("/api/admin/lifecycle", dependencies=[Depends(require_admin)])
    async def admin_lifecycle(payload: LifecycleRequest) -> JSONResponse:
        if runtime.lifecycle_handler is None:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="この起動方法では終了・再起動を操作できません。",
            )
        if runtime.lifecycle_action is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="終了または再起動をすでに開始しています。",
            )
        try:
            runtime.lifecycle_handler(payload.action)
        except RuntimeError as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=str(exc),
            ) from exc
        runtime.lifecycle_action = payload.action
        message = "再起動を開始します。" if payload.action == "restart" else "Praxisを終了します。"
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
                detail="接続中のスマートフォンがありません。",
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
                    "message": "スマートフォンから応答がありません。画面を開いた状態で再試行してください。",
                }
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="スマートフォンへ振動テストを送信できませんでした。",
            ) from exc
        finally:
            runtime.pending_haptic_tests.pop(request_id, None)

        if not result["supported"]:
            return {
                "status": "unsupported",
                "message": "スマートフォンのブラウザは振動APIに対応していません。Android版Chromeで開いてください。",
            }
        if not result["user_activated"]:
            return {
                "status": "needs-interaction",
                "message": "スマートフォン画面を一度タップしてから再試行してください。",
            }
        if not result["accepted"]:
            return {
                "status": "rejected",
                "message": "振動がブラウザまたはAndroidの設定で無効になっています。",
            }
        return {
            "status": "accepted",
            "message": "スマートフォンへ振動テストを送信しました。",
        }

    @app.post("/api/admin/test-action/{preset_id}", dependencies=[Depends(require_admin)])
    async def test_action(preset_id: str) -> JSONResponse:
        preset = runtime.store.config.find_preset(preset_id)
        if not preset:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="プリセットがありません。")
        result = await runtime.actions.execute(preset, request_id="admin-test")  # type: ignore[union-attr]
        return JSONResponse(result.model_dump(mode="json"))

    @app.websocket("/ws/mobile")
    async def mobile_socket(websocket: WebSocket) -> None:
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
        async with runtime.active_lock:
            if runtime.active_socket and runtime.active_device_id != device.id:
                await websocket.send_json({"type": "busy", "message": "別の端末が接続中です。"})
                await websocket.close(code=4409, reason="Another device is active")
                return
            old_socket = runtime.active_socket if runtime.active_device_id == device.id else None
            runtime.active_socket = websocket
            runtime.active_device_id = device.id
            runtime.active_connection = connection
            runtime.active_keyboard_session_id = None
            runtime.active_keyboard_component_id = None
            runtime.active_keyboard_state_version = 0
            runtime.active_keyboard_value = None
            runtime.active_keyboard_protocol = KEYBOARD_SYNC_PROTOCOL_VERSION
            refresh_task = runtime.keyboard_refresh_task
            runtime.keyboard_refresh_task = None
        _remember_successful_advertise_host(runtime, connection)
        if refresh_task:
            refresh_task.cancel()
        runtime.actions.cancel_active_text_edit()  # type: ignore[union-attr]
        if old_socket and old_socket is not websocket:
            try:
                await old_socket.close(code=4001, reason="Reconnected")
            except Exception:
                pass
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
            async with runtime.active_lock:
                if runtime.active_socket is websocket:
                    runtime.active_socket = None
                    runtime.active_device_id = None
                    runtime.active_connection = None
                    runtime.active_keyboard_session_id = None
                    runtime.active_keyboard_component_id = None
                    runtime.active_keyboard_state_version = 0
                    runtime.active_keyboard_value = None
                    runtime.active_keyboard_protocol = KEYBOARD_SYNC_PROTOCOL_VERSION
                    refresh_task = runtime.keyboard_refresh_task
                    runtime.keyboard_refresh_task = None
                    cleared_keyboard = True
                else:
                    refresh_task = None
                    cleared_keyboard = False
            if refresh_task:
                refresh_task.cancel()
            if cleared_keyboard:
                runtime.actions.cancel_active_text_edit()  # type: ignore[union-attr]
            runtime.input_backend.release_all()  # type: ignore[union-attr]

    return app


def _transfer_directory(runtime: Runtime) -> Path:
    configured = Path(os.path.expandvars(os.path.expanduser(runtime.store.config.server.transfer_directory)))
    if not configured.is_absolute():
        configured = runtime.project_dir / configured
    configured.mkdir(parents=True, exist_ok=True)
    return configured


def build_mobile_payload(runtime: Runtime, device: Device) -> dict[str, Any]:
    config = runtime.store.config
    profiles = _device_profiles(config, device)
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
        presets.append(item)
    return {
        "server": {
            "name": config.server.display_name,
            "hide_unsupported": config.server.hide_unsupported_mobile_components,
            "max_upload_mb": config.server.max_upload_mb,
            "transfer_directory": str(_transfer_directory(runtime)),
            "keyboard_sync_protocol": KEYBOARD_SYNC_PROTOCOL_VERSION,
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
        "state": runtime.actions.state_snapshot(),  # type: ignore[union-attr]
    }


def build_admin_payload(runtime: Runtime) -> dict[str, Any]:
    config = runtime.store.config
    current_pair_token = runtime.pair_tokens.current()
    discovered_addresses = discover_ipv4_addresses()
    pairing_addresses = {
        item.address for item in pairing_ipv4_addresses(discovered_addresses)
    }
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
            "active_device_id": runtime.active_device_id,
            "active_connection": runtime.active_connection,
            "input_backend": type(runtime.input_backend).__name__,
            "version": runtime.version,
            "build_id": runtime.build_id,
            "instance_id": runtime.instance_id,
            "lifecycle_available": runtime.lifecycle_handler is not None,
            "lifecycle_action": runtime.lifecycle_action,
            "mdns": {
                "hostname": runtime.stable_host,
                "supported": bool(runtime.mdns_status and runtime.mdns_status.supported),
                "reason": runtime.mdns_status.reason if runtime.mdns_status else "サーバー起動後に判定します。",
            },
        },
        "stream_state": runtime.latest_stream_state,
    }


async def _send_active(runtime: Runtime, message: dict[str, Any]) -> None:
    async with runtime.active_send_lock:
        socket = runtime.active_socket
        if socket:
            try:
                await socket.send_json(message)
            except Exception:
                pass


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
    if not session_id or (
        expected_session_id is not None and session_id != expected_session_id
    ):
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
    websocket: WebSocket,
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

    if kind == "heartbeat":
        await websocket.send_json({"type": "heartbeat", "at": utc_now_iso()})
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
            await websocket.send_json({"type": "error", "request_id": request_id, "message": "プロファイルが許可されていません。"})
            return False

        def update(candidate: AppConfig) -> None:
            target = candidate.find_device(device.id)
            if target:
                target.active_profile_id = profile_id

        runtime.store.mutate(update)
        await websocket.send_json({"type": "profile_selected", "profile_id": profile_id})
        return False

    if kind == "action":
        if not _permission(device, Permission.ACTION_EXECUTE):
            await websocket.send_json({"type": "error", "request_id": request_id, "message": "アクション実行権限がありません。"})
            return False
        preset_id = str(message.get("preset_id", ""))
        if preset_id not in _preset_ids_for_device(config, device):
            await websocket.send_json({"type": "error", "request_id": request_id, "message": "このアクションは端末に割り当てられていません。"})
            return False
        preset = config.find_preset(preset_id)
        if not preset:
            await websocket.send_json({"type": "error", "request_id": request_id, "message": "アクションが見つかりません。"})
            return False
        value_raw = message.get("value")
        value = float(value_raw) if isinstance(value_raw, (int, float)) and math.isfinite(value_raw) else None
        variables = message.get("variables") if isinstance(message.get("variables"), dict) else {}
        result = await runtime.actions.execute(preset, request_id=request_id, value=value, variables=variables)  # type: ignore[union-attr]
        await websocket.send_json({"type": "action_result", "result": result.model_dump(mode="json")})
        return False

    if kind == "keyboard_activate":
        if not _permission(device, Permission.INPUT_KEYBOARD):
            await websocket.send_json({"type": "error", "request_id": request_id, "message": "キーボード入力権限がありません。"})
            return False
        if not _permission(device, Permission.CLIPBOARD_READ):
            await websocket.send_json({"type": "error", "request_id": request_id, "message": "PC入力欄の同期にはクリップボード読取権限が必要です。"})
            return False
        if not _permission(device, Permission.CLIPBOARD_WRITE):
            await websocket.send_json({"type": "error", "request_id": request_id, "message": "PC入力欄の同期にはクリップボード書込権限が必要です。"})
            return False
        if not runtime.capabilities.get("keyboard_input", {}).get("supported"):
            await websocket.send_json({"type": "error", "request_id": request_id, "message": "このPCではキーボード入力を利用できません。"})
            return False
        if not runtime.capabilities.get("clipboard", {}).get("supported"):
            reason = runtime.capabilities.get("clipboard", {}).get("reason") or "PCのクリップボードを利用できません。"
            await websocket.send_json({"type": "error", "request_id": request_id, "message": f"PC入力欄を同期できません: {reason}"})
            return False
        component_id = str(message.get("component_id", ""))
        component = _component_for_device(config, device, component_id)
        if not component or component.type != "keyboard":
            await websocket.send_json({"type": "error", "request_id": request_id, "message": "キーボード部品がこの端末に割り当てられていません。"})
            return False
        session_id = str(message.get("session_id", ""))[:120]
        if not session_id:
            await websocket.send_json({"type": "error", "request_id": request_id, "message": "キーボード同期セッションがありません。"})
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
                raise RuntimeError("PC入力欄が20,000文字を超えているため同期できません。")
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
            await websocket.send_json({"type": "error", "request_id": request_id, "message": f"PC入力欄を同期できません: {exc}"})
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
            await websocket.send_json({"type": "error", "request_id": request_id, "message": "キーボード入力権限がありません。"})
            return False
        if not _permission(device, Permission.CLIPBOARD_WRITE):
            await websocket.send_json({"type": "error", "request_id": request_id, "message": "キーボード入力にはクリップボード書込権限が必要です。"})
            return False
        if not runtime.capabilities.get("keyboard_input", {}).get("supported"):
            await websocket.send_json({"type": "error", "request_id": request_id, "message": "このPCではキーボード入力を利用できません。"})
            return False
        component_id = str(message.get("component_id", ""))
        component = _component_for_device(config, device, component_id)
        if not component or component.type != "keyboard":
            await websocket.send_json({"type": "error", "request_id": request_id, "message": "キーボード部品がこの端末に割り当てられていません。"})
            return False
        session_id = str(message.get("session_id", ""))
        if (
            runtime.active_keyboard_session_id != session_id
            or runtime.active_keyboard_component_id != component.id
        ):
            await websocket.send_json({"type": "keyboard_reset", "session_id": session_id, "reason": "inactive"})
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
                    await websocket.send_json({"type": "error", "request_id": request_id, "message": f"キーボード入力を送信できません: {exc}"})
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
                await runtime.actions.edit_active_text(delete_before, text)  # type: ignore[union-attr]
            except Exception as exc:
                await _reset_active_keyboard(
                    runtime,
                    "edit_failed",
                    expected_session_id=session_id,
                )
                await websocket.send_json({"type": "error", "request_id": request_id, "message": f"キーボード入力を送信できません: {exc}"})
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

    if kind.startswith("pointer_") or kind == "scroll":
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
        return False

    if kind == "clipboard_get":
        if not _permission(device, Permission.CLIPBOARD_READ):
            await websocket.send_json({"type": "error", "request_id": request_id, "message": "クリップボード読取権限がありません。"})
            return False
        try:
            text = runtime.actions.get_pc_clipboard()  # type: ignore[union-attr]
            await websocket.send_json({"type": "clipboard_value", "request_id": request_id, "text": text[:1_000_000]})
        except Exception as exc:
            await websocket.send_json({"type": "error", "request_id": request_id, "message": f"クリップボードを取得できません: {exc}"})
        return False

    if kind == "clipboard_set":
        if not _permission(device, Permission.CLIPBOARD_WRITE):
            await websocket.send_json({"type": "error", "request_id": request_id, "message": "クリップボード書込権限がありません。"})
            return False
        text = str(message.get("text", ""))[:1_000_000]
        try:
            runtime.actions.set_pc_clipboard(text)  # type: ignore[union-attr]
            await websocket.send_json({"type": "action_result", "result": {"request_id": request_id, "status": "ok", "message": "PCのクリップボードへ送信しました。", "state": {}, "state_quality": "observed", "question": None}})
        except Exception as exc:
            await websocket.send_json({"type": "error", "request_id": request_id, "message": f"クリップボードへ送信できません: {exc}"})
        return False

    if kind in {"joystick", "sensor"}:
        permission = Permission.JOYSTICK_STREAM if kind == "joystick" else Permission.SENSOR_STREAM
        if not _permission(device, permission):
            return False
        component_id = str(message.get("component_id", ""))
        component = _component_for_device(config, device, component_id)
        if not component or component.type != kind:
            return False
        now = asyncio.get_running_loop().time()
        rate_hz = _bounded_float(component.config.get("rate_hz"), 30.0, 1.0, 60.0)
        key = (device.id, component.id)
        if now - runtime.stream_last_seen.get(key, 0.0) < 1.0 / rate_hz:
            return False
        runtime.stream_last_seen[key] = now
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
        runtime.latest_stream_state[component.id] = {"type": kind, "payload": clean_payload, "at": utc_now_iso()}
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
                if now - runtime.stream_last_seen.get((device.id, f"action:{component.id}"), 0.0) >= 0.1:
                    runtime.stream_last_seen[(device.id, f"action:{component.id}")] = now
                    await runtime.actions.execute(preset, variables=variables)  # type: ignore[union-attr]
        return False

    return False
