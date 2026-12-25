"""Local phone setup, with a separate HTTPS origin for the installed PWA."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import ipaddress
import os
import platform
import secrets
import socket
import tempfile
import time
import webbrowser
from contextlib import AsyncExitStack, asynccontextmanager, nullcontext, suppress
from pathlib import Path

import uvicorn
from fastapi import FastAPI, HTTPException
from platformdirs import user_data_dir
from starlette.requests import HTTPConnection, Request
from starlette.responses import FileResponse, JSONResponse, RedirectResponse, Response

from praxis import __version__
from praxis.app import PAIRING_QR_TTL_SECONDS, _qr_data_url, create_app, shortcut_request
from praxis.mail import PraxisMail
from praxis.network import default_ipv4_source, discover_ipv4_addresses
from praxis.security import PairTokenManager, utc_now
from praxis.web_assets import STATIC_DIR

ROOT = Path(__file__).resolve().parents[1]
PREVIEW = ROOT / "dist/Praxis-Public-Preview/Praxis-Preview.apk"
LOCAL = "127.0.0.1"
APK_LIFETIME = 30 * 60
WEB_LIFETIME = 60 * 60  # PC-only trial
CERT_LIFETIME = 15 * 60
CODE_LIFETIME = 180
CODE_ATTEMPTS = 5
DATA = Path(user_data_dir("PraxisPreview", "PraxisPreview")) / "pwa"
IPHONE_FILES = {
    "/iphone": ("iphone.html", "text/html"),
    "/iphone.js": ("iphone.js", "text/javascript"),
    "/PraxisMail.shortcut": ("PraxisMail.shortcut", "application/octet-stream"),
}
SHORTCUT_SHA256 = "418a3a0837eea57cdb8f8299e5d170ec52c54a50a59d9875e7fd05eafc302360"
HEADERS = {
    "Cache-Control": "private, no-store",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Content-Security-Policy": "default-src 'self'; script-src 'self'; style-src 'self'; "
    "img-src 'self' data:; base-uri 'none'; form-action 'self'; frame-ancestors 'none'",
}
FILES = {
    "/setup": Path(__file__).with_name("phone_setup.html"),
    "/setup/style.css": Path(__file__).with_name("phone_setup.css"),
    "/setup/app.js": Path(__file__).with_name("phone_setup.js"),
    "/setup/mail.js": STATIC_DIR / "mail.js",
    "/setup/mail.css": STATIC_DIR / "mail.css",
    "/setup/shortcuts.css": STATIC_DIR / "shortcuts.css",
    "/setup/shortcuts.js": STATIC_DIR / "shortcuts.js",
    "/setup/logo.png": STATIC_DIR / "praxis-wordmark-black.png",
    "/setup/phone.png": ROOT / "docs/ui/2026-12-22/appearance/ui-contrast.png",
    "/setup/medium.ttf": STATIC_DIR / "fonts/PraxisSans-Medium.ttf",
    "/setup/bold.ttf": STATIC_DIR / "fonts/PraxisSans-Bold.ttf",
}


def lan_addresses():
    for item in discover_ipv4_addresses():
        if item.kind not in {"wifi", "ethernet", "usb", "network"} or not item.network:
            continue
        interface = ipaddress.IPv4Interface(f"{item.address}/{item.prefix_length}")
        if (
            any(interface.ip in block for block in PRIVATE_NETWORKS)
            and interface.network.is_private
        ):
            yield item, interface


PRIVATE_NETWORKS = tuple(
    map(ipaddress.IPv4Network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))
)


def lan_address(address=None):
    choices = list(lan_addresses())
    if address:
        for item, interface in choices:
            if item.address == address:
                return interface
        raise SystemExit("The selected LAN address is not active. Check --list.")
    default = default_ipv4_source()
    # Hardware type alone does not say whether two clients can reach each other.
    for item, interface in choices:
        if item.address == default:
            return interface
    for item, interface in choices:
        if item.route_preferred:
            return interface
    if choices:
        return choices[0][1]
    raise SystemExit("Connect this PC to a private LAN, Wi-Fi or personal hotspot first.")


def prepare_tls(directory, address):
    if __package__:
        from .create_pwa_certificate import create
    else:
        from create_pwa_certificate import create
    # Keep the authority and leaf outside the Web data/transfer directories.
    create(directory, [str(address)])
    return (directory / "public/Praxis-CA.cer").read_bytes()


def check_environment():
    """Check setup prerequisites without registering a phone or starting the server."""
    from cryptography import __version__ as crypto_version

    from praxis.capabilities import _pynput_available

    if not all(file.is_file() for file in FILES.values()):
        raise SystemExit("Incomplete Praxis installation. Use a fresh clone.")
    system = platform.system()
    print(f"Environment installed. {system}, Python {platform.python_version()}, cryptography {crypto_version}.")
    if system == "Linux" and (
        os.getenv("WAYLAND_DISPLAY") or os.getenv("XDG_SESSION_TYPE", "").lower() == "wayland"
        or not os.getenv("DISPLAY")
    ):
        print("Desktop input unavailable. Start from an X11 desktop session.")
    elif system not in {"Linux", "Windows"}:
        print("This PC platform is outside the tested targets.")
    elif _pynput_available()[0]:
        print("Desktop input library loaded. No mouse or keyboard input sent.")
    else:
        print("Desktop input library unavailable. Check the desktop session.")
    interfaces = list(lan_addresses())
    if not interfaces:
        print("No eligible LAN. Connect to a trusted network before starting.")
    elif len(interfaces) > 1:
        print("Multiple LAN addresses. Check the address on the PC before pairing.")
    else:
        print("One eligible LAN address found.")
    print("No server started. Certificate, phone reachability and input remain untested.")


class PhoneSetup:
    def __init__(
        self,
        interface,
        port,
        apk=PREVIEW,
        *,
        mock_input=False,
        https_port=8780,
        directory=DATA,
        certificate=None,
        pwa_only=False,
    ):
        self.interface = interface
        self.port = port
        self.https_port = https_port
        self.lan = f"{interface.ip}:{port}"
        self.secure = f"{interface.ip}:{https_port}"
        self.local = f"{LOCAL}:{port}"
        self.directory = directory
        self.certificate = certificate
        self.cert_until = 0
        self.cert_path = None
        self.cert_qr = None
        self.cert_requested = False
        self.web_reached = False
        self.pwa_only = pwa_only
        self.install_qr = _qr_data_url(f"https://{self.secure}/static/add.html") if pwa_only else None
        if pwa_only:
            apk = None
        self.apk = apk
        self.digest = apk.with_suffix(".apk.sha256").read_text().split()[0] if apk else None
        self.apk_until = 0
        self.download = None
        self.mock_input = mock_input
        self.lock = asyncio.Lock()
        self.web = None
        self.mail = None
        self.web_stack = None
        self.web_until = 0
        self.web_host = None
        self.web_qr = None
        self.clear_code()
        self.api = FastAPI(lifespan=self.lifespan, docs_url=None, redoc_url=None, openapi_url=None)
        if apk:
            self.new_download()
        if certificate:
            self.new_certificate_link()

    def new_certificate_link(self):
        self.cert_path = f"/trust/{secrets.token_urlsafe(24)}/Praxis-CA.crt"
        self.cert_qr = _qr_data_url(f"http://{self.lan}{self.cert_path}")
        self.cert_until = time.monotonic() + CERT_LIFETIME
        self.cert_requested = False

    def new_download(self):
        with self.apk.open("rb") as stream:
            before = os.fstat(stream.fileno())
            digest = hashlib.sha256()
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        if not secrets.compare_digest(digest.hexdigest(), self.digest):
            raise ValueError("APK checksum mismatch. Sharing is disabled.")
        self.verified = before
        self.download = f"/download/{secrets.token_urlsafe(24)}/{self.apk.name}"
        self.apk_qr = _qr_data_url(f"http://{self.lan}{self.download}")
        self.apk_until = time.monotonic() + APK_LIFETIME

    def apk_available(self):
        if time.monotonic() >= self.apk_until:
            return False
        try:
            current = self.apk.stat()
        except OSError:
            return False
        return (current.st_ino, current.st_size, current.st_mtime_ns) == (
            self.verified.st_ino,
            self.verified.st_size,
            self.verified.st_mtime_ns,
        )

    async def start_web(self, host):
        await self.stop_web()
        async with AsyncExitStack() as stack:
            local = host == LOCAL
            directory = (
                Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="praxis-web-")))
                if local
                else self.directory / "site"
            )
            directory.mkdir(parents=True, exist_ok=True, mode=0o700)
            # "both" with Bluetooth disabled creates only the HTTP/WebSocket service.
            web = create_app(
                data_dir=directory,
                project_dir=directory,
                advertise_host=host,
                bind_host=host,
                port=self.port if local else self.https_port,
                scheme="http" if local else "https",
                connection_mode="both",
                enable_bluetooth=False,
                enable_mdns=False,
                mock_input=self.mock_input,
                allow_pairing_code=not local,
                enable_display=not self.pwa_only,
                enable_file_transfer=not self.pwa_only,
            )
            await stack.enter_async_context(web.router.lifespan_context(web))
            self.web_stack = stack.pop_all()
            self.web_host = host
            self.web_until = time.monotonic() + WEB_LIFETIME if local else float("inf")
            self.web = web
            if not local:
                self.mail = PraxisMail(web.state.runtime, f"http://{self.local}/setup#mail")
            if self.pwa_only:
                # The installation QR is a public URL. Only a local user can issue
                # the short-lived pairing code. No reusable credentials in URLs.
                web.state.runtime.pair_tokens = PairTokenManager()
                return None
            return self.new_pairing()

    def new_pairing(self):
        self.clear_code()
        runtime = self.web.state.runtime
        # Retire previous and scanned-but-unused tokens when replacing a code.
        runtime.pair_tokens = PairTokenManager()
        token = runtime.pair_tokens.issue(PAIRING_QR_TTL_SECONDS)
        origin = f"http://{self.local}" if self.web_host == LOCAL else f"https://{self.secure}"
        url = f"{origin}/pair?t={token.value}"
        self.web_reached = False
        self.web_qr = _qr_data_url(url)
        return url

    def clear_code(self):
        self.code = None
        self.code_until = 0
        self.code_attempts = 0

    def new_code(self):
        # Only the local setup page can open this short, bounded pairing window.
        self.web.state.runtime.pair_tokens = PairTokenManager()
        self.web_qr = None
        self.web_reached = False
        self.code = f"{secrets.randbelow(100_000_000):08d}"
        self.code_until = time.monotonic() + CODE_LIFETIME
        self.code_attempts = CODE_ATTEMPTS

    async def exchange_code(self, request):
        if request.method != "POST" or request.headers.get("origin") != f"https://{self.secure}":
            return Response(status_code=403, headers=HEADERS)
        if request.headers.get("content-length") != "8" or request.headers.get("transfer-encoding"):
            return Response(status_code=400, headers=HEADERS)
        digits = await request.body()
        if len(digits) != 8 or not digits.isdigit():
            return Response(status_code=400, headers=HEADERS)
        async with self.lock:
            if (
                not self.web or self.web_host == LOCAL or not self.code
                or time.monotonic() >= self.code_until or self.web.state.runtime.active_device_id
            ):
                return Response(status_code=410, headers=HEADERS)
            # One budget across all peers. Neither code nor token goes into a URL.
            if not secrets.compare_digest(self.code.encode("ascii"), digits):
                self.code_attempts -= 1
                if self.code_attempts <= 0:
                    self.clear_code()
                    return Response(status_code=410, headers=HEADERS)
                return Response(status_code=401, headers=HEADERS)
            self.clear_code()
            token = self.web.state.runtime.pair_tokens.issue(30)
            return JSONResponse({"pair_token": token.value}, headers=HEADERS)

    async def stop_web(self):
        self.clear_code()
        if self.mail:
            self.mail.close()
            self.mail = None
        stack, self.web_stack = self.web_stack, None
        self.web = self.web_host = None
        self.web_until = 0
        self.web_qr = None
        if stack:
            await stack.aclose()

    async def expire(self):
        while True:
            await asyncio.sleep(1)
            async with self.lock:
                if self.mail:
                    self.mail.prune()
                if self.web and time.monotonic() >= self.web_until:
                    await self.stop_web()
                if self.code and (time.monotonic() >= self.code_until or self.web.state.runtime.active_device_id):
                    self.clear_code()

    @asynccontextmanager
    async def lifespan(self, _app):
        task = asyncio.create_task(self.expire())
        try:
            yield
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
            await self.stop_web()

    def status(self):
        now = time.monotonic()
        runtime = self.web.state.runtime if self.web else None
        token = runtime.pair_tokens.current() if runtime else None
        return JSONResponse(
            {
                "address": str(self.interface.ip),
                "version": __version__,
                "pwaOnly": self.pwa_only,
                "installQR": self.install_qr if self.web else None,
                "httpsOrigin": f"https://{self.secure}",
                "hasAPK": bool(self.apk),
                "certQR": self.cert_qr if self.cert_until > now else None,
                "certSeconds": max(0, int(self.cert_until - now)),
                "certRequested": self.cert_requested,
                "fingerprint": hashlib.sha256(self.certificate).hexdigest()
                if self.certificate
                else None,
                "webReached": self.web_reached,
                "webCode": self.code if self.code_until > now and not runtime.active_device_id else None,
                "codeSeconds": max(0, int(self.code_until - now)),
                "apkQR": self.apk_qr if self.apk_available() else None,
                "apkSeconds": max(0, int(self.apk_until - now)),
                "size": round(self.verified.st_size / 1_000_000, 1) if self.apk else 0,
                "sha256": self.digest,
                "web": "pc" if self.web_host == LOCAL else "wifi" if self.web else None,
                "connected": bool(runtime and runtime.active_device_id),
                "canForget": bool(self.pwa_only and runtime and runtime.store.config.devices),
                "webSeconds": max(0, int(self.web_until - now)) if self.web_host == LOCAL else None,
                "webQR": self.web_qr if token and self.web_host != LOCAL else None,
                "pairSeconds": max(0, int((token.expires_at - utc_now()).total_seconds()))
                if token
                else 0,
            },
            headers=HEADERS,
        )

    async def mail_response(self, request, *, pc):
        expected = f"http://{self.local}" if pc else f"https://{self.secure}"
        origin = request.headers.get("origin")
        # Native iOS Shortcuts sends no Origin. Only its two scoped routes accept
        # that form of POST. They authenticate with a separate X-Praxis-Key.
        ios = not pc and request.url.path.startswith("/api/mail/ios/")
        if (origin is not None or (request.method != "GET" and not ios)) and origin != expected:
            return Response(status_code=403, headers=HEADERS)
        if not self.mail:
            return JSONResponse({"detail": "Start Web first."}, 409, headers=HEADERS)
        try:
            if ios:
                result = await self.mail.shortcut(request)
            else:
                result = await self.mail.handle(request, pc=pc)
        except HTTPException as error:
            detail = {"detail": error.detail}
            if request.url.path == "/api/mail/ios/contacts":
                detail["recipients"] = []
            return JSONResponse(detail, error.status_code, headers=HEADERS)
        if isinstance(result, Response):
            result.headers.update(HEADERS)
            return result
        if pc and "ticket" in result:
            # Only the fragment contains the one-use grant. It never reaches a GET log.
            url = f"https://{self.secure}/iphone#{result['ticket']}"
            result = {"qr": _qr_data_url(url)}
        if pc and "code" in result:
            result["url"] = f"https://{self.secure}/static/mail.html"
            result["qr"] = _qr_data_url(result["url"])
        return JSONResponse(result, headers=HEADERS)

    async def control(self, request):
        path = request.url.path
        if path.startswith("/setup/mail/"):
            return await self.mail_response(request, pc=True)
        if path == "/setup/shortcuts" and request.method in {"GET", "PUT"}:
            origin = request.headers.get("origin")
            if (request.method == "PUT" or origin) and origin != f"http://{self.local}":
                return Response(status_code=403, headers=HEADERS)
            if not self.web:
                return JSONResponse({"detail": "Start Web first."}, 409, headers=HEADERS)
            try:
                result = await shortcut_request(self.web.state.runtime, request)
            except HTTPException as error:
                return JSONResponse({"detail": error.detail}, error.status_code, headers=HEADERS)
            return JSONResponse(result, headers=HEADERS)
        if request.method == "GET":
            if path in FILES:
                return FileResponse(FILES[path], headers=HEADERS)
            if path == "/setup/state":
                return self.status()
        if request.method != "POST" or request.headers.get("origin") != f"http://{self.local}":
            return Response(status_code=403)
        async with self.lock:
            if self.pwa_only and path in ("/setup/pc", "/setup/pair"):
                return Response(status_code=404)
            if path == "/setup/certificate" and self.certificate:
                self.new_certificate_link()
            elif path == "/setup/renew" and self.apk:
                self.new_download()
            elif path == "/setup/hide":
                self.apk_until = 0
            elif path == "/setup/stop":
                await self.stop_web()
            elif path == "/setup/forget" and self.pwa_only and self.web:
                store = self.web.state.runtime.store
                await self.stop_web()

                def forget(config):
                    config.devices.clear()
                    config.mail_iphone_hash = None

                store.mutate(forget)
            elif path == "/setup/start":
                if self.web_host != str(self.interface.ip):
                    await self.start_web(str(self.interface.ip))
                elif not self.pwa_only:
                    self.new_pairing()
            elif path == "/setup/pc":
                return RedirectResponse(
                    await self.start_web(LOCAL), status_code=303, headers=HEADERS
                )
            elif path == "/setup/pair" and self.web and self.web_host != LOCAL:
                self.new_pairing()
            elif path == "/setup/code" and self.web and self.web_host != LOCAL:
                if self.web.state.runtime.active_device_id:
                    return Response(status_code=409, headers=HEADERS)
                self.new_code()
            else:
                return Response(status_code=404)
            return self.status()

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":
            return await self.api(scope, receive, send)
        req = Request(scope, receive) if scope["type"] == "http" else HTTPConnection(scope)
        host = req.headers.get("host")
        peer = ipaddress.ip_address(req.client.host)
        destination = scope["server"][0]
        scheme = scope["scheme"]
        local = (
            host == self.local
            and destination == LOCAL
            and peer.is_loopback
            and scheme in {"http", "ws"}
        )
        same_lan = destination == str(self.interface.ip) and peer in self.interface.network
        download = same_lan and host == self.lan and scheme == "http"
        secure = same_lan and host == self.secure and scheme in {"https", "wss"}
        path = scope["path"]
        http = scope["type"] == "http"
        if local and path.startswith("/setup") and http:
            response = await self.control(req)
        elif (
            download
            and http
            and req.method in ("GET", "HEAD")
            and path == self.cert_path
            and time.monotonic() < self.cert_until
        ):
            if req.method == "GET":
                self.cert_requested = True
            response = Response(
                self.certificate,
                media_type="application/x-x509-ca-cert",
                headers={**HEADERS, "Content-Disposition": 'attachment; filename="Praxis-CA.crt"'},
            )
        elif (
            download
            and http
            and req.method in ("GET", "HEAD")
            and path == self.download
            and self.apk_available()
        ):
            response = FileResponse(
                self.apk,
                filename=self.apk.name,
                headers=HEADERS,
                media_type="application/vnd.android.package-archive",
            )
        elif (
            self.web
            and time.monotonic() < self.web_until
            and ((local and self.web_host == LOCAL) or (secure and self.web_host != LOCAL))
            and not path.startswith(("/admin", "/api/admin", "/setup", "/download"))
            and not (self.pwa_only and path.startswith((
                "/api/watch", "/api/mobile/watch", "/docs", "/redoc", "/openapi.json", "/pair",
            )))
        ):
            if secure and http and path in IPHONE_FILES and req.method in ("GET", "HEAD"):
                name, mime = IPHONE_FILES[path]
                data = (ROOT / "scripts" / name).read_bytes()
                headers = dict(HEADERS)
                if name == "PraxisMail.shortcut":
                    if hashlib.sha256(data).hexdigest() != SHORTCUT_SHA256:
                        return await Response(status_code=503, headers=headers)(scope, receive, send)
                    headers["Content-Disposition"] = 'attachment; filename="PraxisMail.shortcut"'
                return await Response(data, media_type=mime, headers=headers)(scope, receive, send)
            if secure and http and path == "/api/pair-code":
                response = await self.exchange_code(req)
                return await response(scope, receive, send)
            if secure and http and path.startswith("/api/mail/"):
                response = await self.mail_response(req, pc=False)
                return await response(scope, receive, send)
            if secure and path == "/pair":
                self.web_reached = True
            return await self.web(scope, receive, send)
        elif not http:
            return await send({"type": "websocket.close", "code": 4403})
        else:
            response = Response("Unavailable. Scan a new code on your PC.", 404, headers=HEADERS)
        await response(scope, receive, send)


class SecureServer(uvicorn.Server):
    def capture_signals(self):
        # The control server owns process signals on this shared event loop.
        return nullcontext()


async def serve(setup, tls, *, open_browser=False):
    options = dict(proxy_headers=False, access_log=False, log_level="warning", interface="asgi3")
    http = uvicorn.Server(uvicorn.Config(setup, **options))
    https = SecureServer(
        uvicorn.Config(
            setup,
            lifespan="off",
            ssl_certfile=str(tls / "server.pem"),
            ssl_keyfile=str(tls / "server-key.pem"),
            **options,
        )
    )
    host = str(setup.interface.ip)
    with (
        socket.create_server((LOCAL, setup.port)) as pc,
        socket.create_server((host, setup.port)) as lan,
        socket.create_server((host, setup.https_port)) as secure,
    ):
        https.config.load()
        task = asyncio.create_task(https.serve(sockets=[secure]))
        try:
            while not https.started:
                if task.done():
                    await task
                    raise RuntimeError("HTTPS startup failed.")
                await asyncio.sleep(0.01)
            print(f"Open http://{setup.local}/setup on this PC.", flush=True)
            if open_browser:
                asyncio.get_running_loop().run_in_executor(
                    None, webbrowser.open, f"http://{setup.local}/setup"
                )
            await http.serve(sockets=[pc, lan])
        finally:
            https.should_exit = True
            await task


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--address", help="Private LAN IPv4 address, detected by default")
    parser.add_argument("--port", type=int, help="PC setup port (PWA 8875, preview 8775)")
    parser.add_argument("--https-port", type=int, help="Phone port (PWA 8880, preview 8780)")
    parser.add_argument("--list", action="store_true", help="List eligible PC interfaces")
    parser.add_argument("--check", action="store_true", help="Check the environment without starting Praxis")
    parser.add_argument("--start-web", action="store_true", help="Enable the HTTPS PWA immediately")
    parser.add_argument(
        "--pwa-only", action="store_true", default=not (ROOT / "src/praxis/display").is_dir(),
        help="Home screen app with local code approval",
    )
    parser.add_argument("--no-browser", action="store_true", help="Do not open the PC setup tab")
    args = parser.parse_args()
    if args.check:
        check_environment()
        return
    # Separate origins keep preview registrations and service workers isolated.
    if args.port is None:
        args.port = 8875 if args.pwa_only else 8775
    if args.https_port is None:
        args.https_port = 8880 if args.pwa_only else 8780
    if args.list:
        default = default_ipv4_source()
        for item, interface in lan_addresses():
            print(
                item.interface,
                item.kind,
                interface,
                "default" if item.address == default else "",
                "overlap" if item.conflicting_interfaces else "",
            )
        return
    interface = lan_address(args.address)
    if not (1 <= args.port <= 65535 and 1 <= args.https_port <= 65535 and args.port != args.https_port):
        parser.error("Choose two different ports between 1 and 65535.")
    directory = Path(user_data_dir("PraxisPWA", "PraxisPWA")) if args.pwa_only else DATA
    tls = directory / "tls"
    certificate = prepare_tls(tls, interface.ip)
    setup = PhoneSetup(
        interface,
        args.port,
        PREVIEW if PREVIEW.exists() else None,
        https_port=args.https_port,
        certificate=certificate,
        directory=directory,
        pwa_only=args.pwa_only,
    )

    async def run():
        if args.start_web or args.pwa_only:
            await setup.start_web(str(interface.ip))
        await serve(setup, tls, open_browser=args.pwa_only and not args.no_browser)

    asyncio.run(run())


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
