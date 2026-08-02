from __future__ import annotations

import argparse
import json
import os
import socket
import ssl
import sys
import threading
import time
import webbrowser
from pathlib import Path
from typing import Any
from urllib.error import URLError
from urllib.request import Request, urlopen

import qrcode
import uvicorn

from .app import (
    PAIRING_QR_TTL_SECONDS,
    LifecycleAction,
    build_identifier,
    create_app,
)
from .network import choose_advertise_host, discover_ipv4_addresses
from .security import is_process_elevated

RESTART_ENVIRONMENT_FLAG = "PRAXIS_RESTARTED"


class ServerController:
    def __init__(self) -> None:
        self.server: uvicorn.Server | None = None
        self.restart_requested = False

    def attach(self, server: uvicorn.Server) -> None:
        self.server = server

    def request(self, action: LifecycleAction) -> None:
        if self.server is None:
            raise RuntimeError("サーバーの起動処理がまだ完了していません。")
        self.restart_requested = action == "restart"
        self.server.should_exit = True


def _local_port_in_use(port: int, *, timeout: float = 0.25) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout):
            return True
    except OSError:
        return False


def _running_praxis_info(scheme: str, port: int) -> dict[str, Any] | None:
    url = f"{scheme}://127.0.0.1:{port}/api/info"
    request = Request(url, headers={"Accept": "application/json"})
    context = ssl._create_unverified_context() if scheme == "https" else None
    try:
        with urlopen(request, timeout=0.75, context=context) as response:
            payload = json.loads(response.read(64 * 1024))
    except (OSError, URLError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    if payload.get("application") == "praxis" or (
        "version" in payload and "secure_context_recommended" in payload
    ):
        return payload
    return None


def _open_browser_when_ready(server: uvicorn.Server, admin_url: str) -> None:
    while not server.started and not server.should_exit:
        time.sleep(0.05)
    if server.started and not server.should_exit:
        webbrowser.open(admin_url)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="praxis",
        description="QRコードでスマートフォンとPCを1対1接続するローカル操作パネル",
    )
    parser.add_argument("--host", default="0.0.0.0", help="待受アドレス（既定: 0.0.0.0）")
    parser.add_argument("--port", type=int, default=8765, help="待受ポート（既定: 8765）")
    parser.add_argument("--advertise-host", help="QRコードに載せるPCのIPアドレス")
    parser.add_argument("--data-dir", type=Path, help="設定データの保存先")
    parser.add_argument("--https-cert", type=Path, help="HTTPS証明書（PEM）")
    parser.add_argument("--https-key", type=Path, help="HTTPS秘密鍵（PEM）")
    parser.add_argument("--mock-input", action="store_true", help="実際のPC入力を行わずイベントを記録する")
    parser.add_argument("--allow-elevated", action="store_true", help="管理者/rootでのサーバー起動を明示許可する")
    parser.add_argument("--no-browser", action="store_true", help="PC編集画面を自動で開かない")
    parser.add_argument("--no-terminal-qr", action="store_true", help="端末に初回QRコードを表示しない")
    parser.add_argument("--no-mdns", action="store_true", help="安定した .local ホスト名の広告を無効にする")
    return parser


def main(argv: list[str] | None = None) -> None:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    args = build_parser().parse_args(raw_argv)
    if is_process_elevated() and not args.allow_elevated:
        print(
            "安全のため、Praxisは管理者/root権限での起動を拒否しました。\n"
            "通常ユーザーで実行してください。意図的な場合のみ --allow-elevated を指定します。",
            file=sys.stderr,
        )
        raise SystemExit(2)
    if bool(args.https_cert) != bool(args.https_key):
        raise SystemExit("--https-cert と --https-key は両方指定してください。")
    for path in (args.https_cert, args.https_key):
        if path and not path.is_file():
            raise SystemExit(f"ファイルがありません: {path}")

    scheme = "https" if args.https_cert else "http"
    admin_url = f"{scheme}://127.0.0.1:{args.port}/admin"
    current_build_id = build_identifier()
    if _local_port_in_use(args.port):
        running = _running_praxis_info(scheme, args.port)
        if running is not None:
            running_build = str(running.get("build_id") or "不明")
            if running_build == current_build_id:
                print(f"Praxisはすでに起動しています（build {running_build}）。")
                if not args.no_browser:
                    webbrowser.open(admin_url)
                return
            print(
                "古いPraxisプロセスが起動中です。\n"
                f"  実行中: {running_build}\n"
                f"  現在のコード: {current_build_id}\n"
                "管理画面の「サーバー設定」から「Praxisを再起動」を選んでください。\n"
                "再起動ボタンがない旧版は、起動した端末でCtrl+Cを押してから起動し直します。",
                file=sys.stderr,
            )
            if not args.no_browser:
                webbrowser.open(f"{admin_url}?restart-required=1")
            raise SystemExit(2)
        raise SystemExit(
            f"ポート{args.port}は別のアプリケーションが使用中です。"
            "Praxisを起動できません。"
        )

    advertise_host = choose_advertise_host(args.advertise_host)
    controller = ServerController()
    app = create_app(
        data_dir=args.data_dir,
        advertise_host=advertise_host,
        bind_host=args.host,
        port=args.port,
        scheme=scheme,
        mock_input=args.mock_input,
        enable_mdns=not args.no_mdns,
        lifecycle_handler=controller.request,
        build_id=current_build_id,
    )
    runtime = app.state.runtime
    token = runtime.pair_tokens.issue(PAIRING_QR_TTL_SECONDS)
    pair_url = f"{scheme}://{advertise_host}:{args.port}/pair/start?t={token.value}"

    print("\nPraxis")
    print(f"  PC編集画面: {admin_url}")
    print(f"  初回ペアリング: {pair_url}")
    print(f"  設定保存先: {runtime.store.config_path}")
    addresses = discover_ipv4_addresses()
    if addresses:
        print("  検出した接続経路:")
        for address in addresses:
            print(f"    - {address.kind:8s} {address.interface}: {address.address}")
    if not args.no_terminal_qr:
        qr = qrcode.QRCode(border=1)
        qr.add_data(pair_url)
        qr.make(fit=True)
        print()
        qr.print_ascii(invert=True)
        print("QRコードは1回使用または期限切れで無効になります。")

    config = uvicorn.Config(
        app=app,
        host=args.host,
        port=args.port,
        ssl_certfile=str(args.https_cert) if args.https_cert else None,
        ssl_keyfile=str(args.https_key) if args.https_key else None,
        ws_per_message_deflate=False,
        log_level="info",
    )
    server = uvicorn.Server(config)
    controller.attach(server)
    restarted = os.environ.pop(RESTART_ENVIRONMENT_FLAG, "") == "1"
    if not args.no_browser and not restarted:
        threading.Thread(
            target=_open_browser_when_ready,
            args=(server, admin_url),
            name="praxis-browser-opener",
            daemon=True,
        ).start()
    try:
        server.run()
    except SystemExit:
        if _local_port_in_use(args.port):
            print(
                f"Praxisを起動できません。ポート{args.port}が使用中です。",
                file=sys.stderr,
            )
        raise

    if controller.restart_requested:
        print("最新版のコードでPraxisを再起動します。")
        os.environ[RESTART_ENVIRONMENT_FLAG] = "1"
        os.execv(
            sys.executable,
            [sys.executable, "-m", "praxis.cli", *raw_argv],
        )


if __name__ == "__main__":
    main()
