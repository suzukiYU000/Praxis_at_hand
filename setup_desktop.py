#!/usr/bin/env python3
from __future__ import annotations

import argparse
import ctypes
import platform
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

APP_NAME = "Praxis"
LEGACY_APP_NAME = "Local" + "Deck"


def detect_system() -> str:
    return platform.system().lower()


def linux_desktop_directory() -> Path:
    if command := shutil.which("xdg-user-dir"):
        result = subprocess.run(
            [command, "DESKTOP"], capture_output=True, check=False, text=True
        )
        if result.returncode == 0 and result.stdout.strip():
            return Path(result.stdout.strip()).expanduser()
    return Path.home() / "Desktop"


def windows_desktop_directory() -> Path:
    buffer = ctypes.create_unicode_buffer(260)
    # CSIDL_DESKTOPDIRECTORY. This follows OneDrive and localized Desktop locations.
    result = ctypes.windll.shell32.SHGetFolderPathW(None, 0x10, None, 0, buffer)
    if result != 0 or not buffer.value:
        return Path.home() / "Desktop"
    return Path(buffer.value)


def desktop_directory(system_name: str) -> Path:
    if system_name == "linux":
        return linux_desktop_directory()
    if system_name == "windows":
        return windows_desktop_directory()
    raise RuntimeError("setup_desktopはWindowsとLinuxに対応しています。")


def _desktop_value(value: str) -> str:
    return value.replace("\\", "\\\\").replace("\n", "\\n")


def linux_entry(project_root: Path) -> str:
    run_script = project_root / "scripts" / "run.sh"
    icon = project_root / "src" / "praxis" / "static" / "icon-512.png"
    return "\n".join(
        [
            "[Desktop Entry]",
            "Version=1.0",
            "Type=Application",
            f"Name={APP_NAME}",
            "Name[ja]=Praxis",
            "Comment=Open the Praxis control surface",
            "Comment[ja]=Praxisを起動してPC編集画面を開きます",
            f'Exec="{_desktop_value(str(run_script))}"',
            f"Path={_desktop_value(str(project_root))}",
            f"Icon={_desktop_value(str(icon))}",
            "Terminal=false",
            "Categories=Utility;Network;",
            "StartupNotify=true",
            "",
        ]
    )


def _powershell_literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def windows_shortcut_command(
    project_root: Path, shortcut_path: Path, powershell: str
) -> str:
    run_script = project_root / "scripts" / "run.ps1"
    icon = project_root / "assets" / "brand" / "praxis-icon.ico"
    arguments = subprocess.list2cmdline(
        ["-WindowStyle", "Hidden", "-ExecutionPolicy", "Bypass", "-File", str(run_script)]
    )
    return "; ".join(
        [
            "$shell = New-Object -ComObject WScript.Shell",
            f"$shortcut = $shell.CreateShortcut({_powershell_literal(str(shortcut_path))})",
            f"$shortcut.TargetPath = {_powershell_literal(powershell)}",
            f"$shortcut.Arguments = {_powershell_literal(arguments)}",
            f"$shortcut.WorkingDirectory = {_powershell_literal(str(project_root))}",
            f"$shortcut.IconLocation = {_powershell_literal(str(icon) + ',0')}",
            "$shortcut.Description = 'Praxisを起動してPC編集画面を開きます'",
            "$shortcut.Save()",
        ]
    )


def install_linux(project_root: Path, target: Path, *, dry_run: bool = False) -> None:
    run_script = project_root / "scripts" / "run.sh"
    if not run_script.is_file():
        raise FileNotFoundError(run_script)
    if dry_run:
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(linux_entry(project_root), encoding="utf-8")
    target.chmod(0o755)
    if gio := shutil.which("gio"):
        subprocess.run(
            [gio, "set", str(target), "metadata::trusted", "true"],
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )


def install_windows(
    project_root: Path,
    target: Path,
    *,
    dry_run: bool = False,
    runner: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
) -> None:
    run_script = project_root / "scripts" / "run.ps1"
    if not run_script.is_file():
        raise FileNotFoundError(run_script)
    powershell = shutil.which("powershell.exe") or shutil.which("powershell") or "powershell.exe"
    if dry_run:
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    runner(
        [
            powershell,
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            windows_shortcut_command(project_root, target, powershell),
        ],
        check=True,
        text=True,
    )


def setup_desktop(
    project_root: Path,
    *,
    system_name: str | None = None,
    target_directory: Path | None = None,
    remove: bool = False,
    dry_run: bool = False,
) -> Path:
    system_name = system_name or detect_system()
    target_directory = target_directory or desktop_directory(system_name)
    suffix = ".desktop" if system_name == "linux" else ".lnk" if system_name == "windows" else ""
    if not suffix:
        raise RuntimeError("setup_desktopはWindowsとLinuxに対応しています。")
    target = target_directory / f"{APP_NAME}{suffix}"
    legacy_target = target_directory / f"{LEGACY_APP_NAME}{suffix}"
    if remove:
        if not dry_run:
            target.unlink(missing_ok=True)
            legacy_target.unlink(missing_ok=True)
        return target
    if not dry_run:
        legacy_target.unlink(missing_ok=True)
    if system_name == "linux":
        install_linux(project_root, target, dry_run=dry_run)
    else:
        install_windows(project_root, target, dry_run=dry_run)
    return target


def main() -> int:
    parser = argparse.ArgumentParser(
        description="WindowsまたはLinuxのデスクトップへPraxisショートカットを作成します。"
    )
    parser.add_argument("--remove", action="store_true", help="作成済みショートカットを削除")
    parser.add_argument("--dry-run", action="store_true", help="書き込まずに作成先だけ確認")
    parser.add_argument("--desktop-dir", type=Path, help="デスクトップフォルダを明示指定")
    parser.add_argument(
        "--skip-setup",
        action="store_true",
        help="依存関係の自動セットアップを省略",
    )
    args = parser.parse_args()
    project_root = Path(__file__).resolve().parent
    try:
        if not args.remove and not args.dry_run and not args.skip_setup:
            subprocess.run(
                [sys.executable, str(project_root / "setup.py")],
                check=True,
                cwd=project_root,
            )
        target = setup_desktop(
            project_root,
            target_directory=args.desktop_dir,
            remove=args.remove,
            dry_run=args.dry_run,
        )
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        parser.exit(1, f"setup_desktop: {exc}\n")
    operation = "削除対象" if args.remove else "作成先"
    suffix = "（dry-run）" if args.dry_run else ""
    print(f"{operation}: {target}{suffix}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
