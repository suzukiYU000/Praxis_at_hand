from __future__ import annotations

import argparse
import sys
import threading
import webbrowser
from pathlib import Path

import qrcode
import uvicorn

from .app import create_app
from .network import choose_advertise_host, discover_ipv4_addresses
from .security import is_process_elevated


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="praxis",
        description="QRコードでスマートフォンとPCを1対1接続するローカル操作パネル",
    )
    parser.add_argument("--host", default="0.0.0.0", help="待受アドレス（既定: 0.0.0.0）")
    parser.add_argument("--port", type=int, default=8765, help="待受ポート（既定: 8765）")
    parser.add_argument("--advertise-host", help="QRコードに載せるPCのIPアドレス")
    parser.add_argument("--data-dir", type=Path, help="設定・受信ファイルの保存先")
    parser.add_argument("--https-cert", type=Path, help="HTTPS証明書（PEM）")
    parser.add_argument("--https-key", type=Path, help="HTTPS秘密鍵（PEM）")
    parser.add_argument("--mock-input", action="store_true", help="実際のPC入力を行わずイベントを記録する")
    parser.add_argument("--allow-elevated", action="store_true", help="管理者/rootでのサーバー起動を明示許可する")
    parser.add_argument("--no-browser", action="store_true", help="PC編集画面を自動で開かない")
    parser.add_argument("--no-terminal-qr", action="store_true", help="端末に初回QRコードを表示しない")
    parser.add_argument("--no-mdns", action="store_true", help="安定した .local ホスト名の広告を無効にする")
    return parser


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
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

    advertise_host = choose_advertise_host(args.advertise_host)
    scheme = "https" if args.https_cert else "http"
    app = create_app(
        data_dir=args.data_dir,
        advertise_host=advertise_host,
        bind_host=args.host,
        port=args.port,
        scheme=scheme,
        mock_input=args.mock_input,
        enable_mdns=not args.no_mdns,
    )
    runtime = app.state.runtime
    admin_url = f"{scheme}://127.0.0.1:{args.port}/admin"
    token = runtime.pair_tokens.issue(runtime.store.config.server.pair_token_ttl_seconds)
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

    if not args.no_browser:
        threading.Timer(0.8, lambda: webbrowser.open(admin_url)).start()

    uvicorn.run(
        app,
        host=args.host,
        port=args.port,
        ssl_certfile=str(args.https_cert) if args.https_cert else None,
        ssl_keyfile=str(args.https_key) if args.https_key else None,
        ws_per_message_deflate=False,
        log_level="info",
    )


if __name__ == "__main__":
    main()
