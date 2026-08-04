#!/usr/bin/env python3
from __future__ import annotations

import argparse
import base64
import ctypes
import json
import os
import platform
import shutil
import subprocess
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

MINIMUM_PYTHON = (3, 10)
BOOTSTRAP_DIRECTORY = ".praxis-bootstrap"
SYNC_STAMP = ".praxis-sync-stamp"
UV_REQUIREMENT = "uv>=0.8,<1"
PIP_DEV_REQUIREMENTS = (
    "httpx2>=2,<3",
    "pytest>=9,<10",
    "pytest-asyncio>=1.1,<2",
    "ruff>=0.12,<1",
)
DEFAULT_PORT = 8765
WINDOWS_FIREWALL_RULE = "Praxis (TCP {port}, LAN and Tailscale)"
TAILSCALE_IPV4_NETWORK = "100.64.0.0/10"

Runner = Callable[..., subprocess.CompletedProcess[str]]


def _powershell_literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def windows_firewall_script(program: Path, port: int) -> str:
    rule_name = WINDOWS_FIREWALL_RULE.format(port=port)
    return "; ".join(
        [
            f"$name = {_powershell_literal(rule_name)}",
            "$existing = Get-NetFirewallRule -DisplayName $name -ErrorAction SilentlyContinue",
            "if ($existing) { $existing | Remove-NetFirewallRule }",
            "New-NetFirewallRule -DisplayName $name -Direction Inbound -Action Allow "
            f"-Protocol TCP -LocalPort {port} -Profile Any "
            f"-RemoteAddress LocalSubnet,{TAILSCALE_IPV4_NETWORK} "
            f"-Program {_powershell_literal(str(program))} | Out-Null",
        ]
    )


def linux_firewall_commands(
    firewall: str,
    port: int,
    subnets: Sequence[str],
    *,
    privilege_prefix: Sequence[str] = (),
) -> list[list[str]]:
    prefix = list(privilege_prefix)
    if firewall == "ufw":
        return [
            [
                *prefix,
                "ufw",
                "allow",
                "from",
                subnet,
                "to",
                "any",
                "port",
                str(port),
                "proto",
                "tcp",
                "comment",
                "Praxis",
            ]
            for subnet in subnets
        ]
    if firewall == "firewalld":
        commands = [
            [
                *prefix,
                "firewall-cmd",
                "--permanent",
                "--add-rich-rule",
                f'rule family="ipv4" source address="{subnet}" '
                f'port port="{port}" protocol="tcp" accept',
            ]
            for subnet in subnets
        ]
        return [*commands, [*prefix, "firewall-cmd", "--reload"]]
    raise RuntimeError(f"未対応のLinuxファイアウォールです: {firewall}")


def uv_executable_name() -> str:
    return "uv.exe" if os.name == "nt" else "uv"


def bootstrap_uv_path(project_root: Path) -> Path:
    scripts_directory = "Scripts" if os.name == "nt" else "bin"
    return project_root / BOOTSTRAP_DIRECTORY / scripts_directory / uv_executable_name()


def bootstrap_python_path(project_root: Path) -> Path:
    if os.name == "nt":
        return project_root / BOOTSTRAP_DIRECTORY / "Scripts" / "python.exe"
    return project_root / BOOTSTRAP_DIRECTORY / "bin" / "python"


def environment_python_path(project_root: Path) -> Path:
    if os.name == "nt":
        return project_root / ".venv" / "Scripts" / "python.exe"
    return project_root / ".venv" / "bin" / "python"


def find_uv(project_root: Path) -> Path | None:
    if discovered := shutil.which("uv"):
        return Path(discovered)
    bundled = bootstrap_uv_path(project_root)
    return bundled if bundled.is_file() else None


def migrate_legacy_bootstrap(project_root: Path) -> None:
    current = project_root / BOOTSTRAP_DIRECTORY
    legacy = project_root / ("." + "local" + "deck-bootstrap")
    if current.exists() or not legacy.exists():
        return
    legacy.rename(current)


def bootstrap_uv(project_root: Path, *, runner: Runner = subprocess.run) -> Path:
    environment = project_root / BOOTSTRAP_DIRECTORY
    print(f"uvが見つからないため、{environment} へ自動導入します。")
    try:
        runner(
            [sys.executable, "-m", "venv", str(environment)],
            check=True,
            cwd=project_root,
        )
    except subprocess.CalledProcessError as exc:
        raise RuntimeError(
            "uv用の仮想環境を作成できませんでした。Linuxでは "
            "python3-venv がインストールされているか確認してください。"
        ) from exc

    environment_python = bootstrap_python_path(project_root)
    runner(
        [
            str(environment_python),
            "-m",
            "pip",
            "install",
            "--disable-pip-version-check",
            UV_REQUIREMENT,
        ],
        check=True,
        cwd=project_root,
    )
    uv = bootstrap_uv_path(project_root)
    if not uv.is_file():
        raise RuntimeError(f"uvの導入後も実行ファイルが見つかりません: {uv}")
    return uv


def setup_environment(
    project_root: Path,
    *,
    include_dev: bool = False,
    prefer_uv: bool = True,
    runner: Runner = subprocess.run,
) -> Path | None:
    if sys.version_info < MINIMUM_PYTHON:
        required = ".".join(map(str, MINIMUM_PYTHON))
        raise RuntimeError(f"Python {required} 以上が必要です。")
    if not (project_root / "pyproject.toml").is_file():
        raise RuntimeError(f"pyproject.tomlが見つかりません: {project_root}")

    uv: Path | None = None
    if prefer_uv:
        try:
            migrate_legacy_bootstrap(project_root)
            uv = find_uv(project_root) or bootstrap_uv(project_root, runner=runner)
            command: Sequence[str] = [str(uv), "sync"]
            if not include_dev:
                command = [*command, "--no-dev"]
            runner(command, check=True, cwd=project_root)
        except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
            print(f"uvを使用できないため、標準venv + pipへ切り替えます: {exc}")
            uv = None
    if uv is None:
        setup_environment_with_pip(project_root, include_dev=include_dev, runner=runner)
    environment = project_root / ".venv"
    environment.mkdir(parents=True, exist_ok=True)
    (environment / SYNC_STAMP).touch()
    return uv


def setup_environment_with_pip(
    project_root: Path,
    *,
    include_dev: bool = False,
    runner: Runner = subprocess.run,
) -> Path:
    environment = project_root / ".venv"
    python = environment_python_path(project_root)
    if not python.is_file():
        try:
            runner(
                [sys.executable, "-m", "venv", str(environment)],
                check=True,
                cwd=project_root,
            )
        except subprocess.CalledProcessError as exc:
            raise RuntimeError(
                "標準venvを作成できませんでした。Linuxではpython3-venvが"
                "インストールされているか確認してください。"
            ) from exc
    command = [
        str(python),
        "-m",
        "pip",
        "install",
        "--disable-pip-version-check",
        "--editable",
        str(project_root),
    ]
    if include_dev:
        command.extend(PIP_DEV_REQUIREMENTS)
    runner(command, check=True, cwd=project_root)
    if not python.is_file():
        raise RuntimeError(f"標準venvのPythonが見つかりません: {python}")
    return python


def reusable_environment_uv(
    project_root: Path, *, runner: Runner = subprocess.run
) -> Path | None:
    """Return uv when the existing Praxis environment can run without syncing."""
    migrate_legacy_bootstrap(project_root)
    uv = find_uv(project_root)
    if uv is None:
        return None
    result = runner(
        [
            str(uv),
            "run",
            "--no-sync",
            "python",
            "-c",
            "import praxis",
        ],
        check=False,
        cwd=project_root,
        capture_output=True,
        text=True,
    )
    return uv if result.returncode == 0 else None


def _environment_python_command(project_root: Path, uv: Path | None, code: str) -> list[str]:
    if uv is not None:
        return [str(uv), "run", "--no-sync", "python", "-c", code]
    return [str(environment_python_path(project_root)), "-c", code]


def praxis_python_path(
    project_root: Path, uv: Path | None, *, runner: Runner = subprocess.run
) -> Path:
    result = runner(
        _environment_python_command(
            project_root,
            uv,
            "import sys; print(getattr(sys, '_base_executable', sys.executable))",
        ),
        check=True,
        cwd=project_root,
        capture_output=True,
        text=True,
    )
    path = Path(result.stdout.strip())
    if not path.is_file():
        raise RuntimeError(f"PraxisのPython実行ファイルを確認できません: {path}")
    return path


def linux_local_subnets(
    project_root: Path, uv: Path | None, *, runner: Runner = subprocess.run
) -> list[str]:
    probe = (
        "import ipaddress,json; "
        "from praxis.network import discover_ipv4_addresses; "
        "routes=discover_ipv4_addresses(); "
        "subnets={str(ipaddress.ip_network(f'{item.address}/{item.prefix_length}', "
        "strict=False)) for item in routes "
        "if item.prefix_length is not None and item.kind in {'usb','wifi','ethernet','network'}}; "
        f"subnets |= ({{'{TAILSCALE_IPV4_NETWORK}'}} if any(item.kind == 'tailscale' for item in routes) else set()); "
        "print(json.dumps(sorted(subnets)))"
    )
    result = runner(
        _environment_python_command(project_root, uv, probe),
        check=True,
        cwd=project_root,
        capture_output=True,
        text=True,
    )
    try:
        subnets = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError("ローカルネットワークを確認できませんでした。") from exc
    if not isinstance(subnets, list) or not subnets or not all(isinstance(item, str) for item in subnets):
        raise RuntimeError("許可対象のローカルIPv4サブネットが見つかりません。")
    return subnets


def _windows_is_elevated() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def configure_windows_firewall(
    program: Path,
    port: int,
    *,
    runner: Runner = subprocess.run,
    elevated: bool | None = None,
) -> None:
    powershell = shutil.which("powershell.exe") or shutil.which("powershell") or "powershell.exe"
    script = windows_firewall_script(program, port)
    encoded_script = base64.b64encode(script.encode("utf-16le")).decode("ascii")
    is_elevated = elevated if elevated is not None else _windows_is_elevated()
    if is_elevated:
        runner(
            [powershell, "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded_script],
            check=True,
        )
        return
    elevate_script = "; ".join(
        [
            f"$shell = {_powershell_literal(powershell)}",
            "$process = Start-Process -FilePath $shell -Verb RunAs -Wait -PassThru "
            f"-ArgumentList @('-NoProfile', '-NonInteractive', '-EncodedCommand', '{encoded_script}')",
            "exit $process.ExitCode",
        ]
    )
    runner([powershell, "-NoProfile", "-NonInteractive", "-Command", elevate_script], check=True)


def configure_linux_firewall(
    port: int,
    subnets: Sequence[str],
    *,
    runner: Runner = subprocess.run,
) -> str:
    firewalld = shutil.which("firewall-cmd")
    ufw = shutil.which("ufw")
    firewall = ""
    if firewalld:
        state = runner(
            [firewalld, "--state"], capture_output=True, text=True, check=False
        )
        if state.returncode == 0 and state.stdout.strip() == "running":
            firewall = "firewalld"
    if not firewall and ufw:
        firewall = "ufw"
    if not firewall:
        detail = "firewalldは停止中です。" if firewalld else ""
        raise RuntimeError(
            "稼働中のfirewalldまたはufwが見つかりません。"
            f"{detail} 使用中のファイアウォールでTCPポートを手動設定してください。"
        )
    privilege_prefix: list[str] = []
    if not hasattr(os, "geteuid") or os.geteuid() != 0:
        sudo = shutil.which("sudo")
        if not sudo:
            raise RuntimeError("Linuxのファイアウォール設定にはroot権限またはsudoが必要です。")
        privilege_prefix = [sudo]
    for command in linux_firewall_commands(
        firewall, port, subnets, privilege_prefix=privilege_prefix
    ):
        runner(command, check=True)
    return firewall


def configure_firewall(
    project_root: Path,
    uv: Path | None,
    *,
    port: int = DEFAULT_PORT,
    system_name: str | None = None,
    runner: Runner = subprocess.run,
) -> str:
    system_name = system_name or platform.system().lower()
    if not 1 <= port <= 65535:
        raise RuntimeError("ポート番号は1から65535の範囲で指定してください。")
    if system_name == "windows":
        configure_windows_firewall(praxis_python_path(project_root, uv, runner=runner), port, runner=runner)
        return "Windows Defender Firewall"
    if system_name == "linux":
        subnets = linux_local_subnets(project_root, uv, runner=runner)
        return configure_linux_firewall(port, subnets, runner=runner)
    raise RuntimeError("ファイアウォールの自動設定はWindowsとLinuxに対応しています。")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Praxisの実行環境を準備します。uvが使えない場合は標準venv + pipへ切り替えます。"
    )
    parser.add_argument(
        "--dev",
        action="store_true",
        help="テスト・Lint用の開発依存関係も同期",
    )
    parser.add_argument(
        "--no-uv",
        action="store_true",
        help="uvを使わず、Python標準venv + pipでセットアップ",
    )
    parser.add_argument(
        "--firewall",
        action="store_true",
        help="PraxisへのLAN／Tailscale内TCP通信をOSファイアウォールで永続許可",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=DEFAULT_PORT,
        help=f"ファイアウォールで許可するTCPポート（既定: {DEFAULT_PORT}）",
    )
    args = parser.parse_args(argv)
    project_root = Path(__file__).resolve().parent
    try:
        uv = (
            reusable_environment_uv(project_root)
            if args.firewall and not args.dev and not args.no_uv
            else None
        )
        reused_environment = uv is not None
        if uv is None:
            uv = setup_environment(
                project_root,
                include_dev=args.dev,
                prefer_uv=not args.no_uv,
            )
        firewall = configure_firewall(project_root, uv, port=args.port) if args.firewall else None
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        parser.exit(1, f"setup: {exc}\n")
    if reused_environment:
        print(f"稼働中のPraxis環境を再同期せず使用しました（uv: {uv}）。")
    else:
        tool = f"uv: {uv}" if uv is not None else "標準venv + pip"
        print(f"Praxisのセットアップが完了しました（{tool}）。")
    if firewall:
        print(f"ファイアウォールを設定しました（{firewall}、TCP {args.port}、LAN／Tailscale限定）。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
