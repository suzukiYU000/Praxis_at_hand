from __future__ import annotations

import configparser
import os
import platform
import shutil
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path


@dataclass(frozen=True)
class ApplicationCandidate:
    id: str
    name: str
    source: str

    def as_dict(self) -> dict[str, str]:
        return asdict(self)


@dataclass(frozen=True)
class _LaunchTarget:
    candidate: ApplicationCandidate
    command: tuple[str, ...] | None = None
    windows_path: Path | None = None


def _linux_application_directories() -> list[Path]:
    data_home = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share"))
    data_dirs = [
        Path(item)
        for item in os.environ.get("XDG_DATA_DIRS", "/usr/local/share:/usr/share").split(":")
        if item
    ]
    return [data_home / "applications", *(item / "applications" for item in data_dirs)]


def _linux_targets() -> list[_LaunchTarget]:
    gio = shutil.which("gio")
    gtk_launch = shutil.which("gtk-launch")
    if not gio and not gtk_launch:
        return []

    targets: list[_LaunchTarget] = []
    seen: set[str] = set()
    for directory in _linux_application_directories():
        if not directory.is_dir():
            continue
        for path in sorted(directory.rglob("*.desktop")):
            desktop_id = path.name
            if desktop_id in seen:
                continue
            # A hidden user entry masks the system copy with the same desktop ID.
            seen.add(desktop_id)
            parser = configparser.ConfigParser(interpolation=None, strict=False)
            try:
                parser.read(path, encoding="utf-8")
                entry = parser["Desktop Entry"]
                if entry.getboolean("Hidden", fallback=False) or entry.getboolean(
                    "NoDisplay", fallback=False
                ):
                    continue
            except (OSError, ValueError, KeyError, configparser.Error):
                continue
            if entry.get("Type", "Application") != "Application":
                continue
            try_exec = entry.get("TryExec", "").strip()
            if try_exec and not shutil.which(try_exec):
                continue
            name = entry.get("Name[ja]", "").strip() or entry.get("Name", "").strip()
            if not name or not entry.get("Exec", "").strip():
                continue
            identifier = f"linux-desktop:{desktop_id}"
            command = (gio, "launch", str(path)) if gio else (gtk_launch, path.stem)
            targets.append(
                _LaunchTarget(
                    ApplicationCandidate(identifier, name, "インストール済みアプリ"),
                    command=command,
                )
            )
    return targets


def _macos_targets() -> list[_LaunchTarget]:
    opener = shutil.which("open") or "/usr/bin/open"
    directories = [
        Path.home() / "Applications",
        Path("/Applications"),
        Path("/System/Applications"),
    ]
    targets: list[_LaunchTarget] = []
    seen: set[Path] = set()
    for directory in directories:
        if not directory.is_dir():
            continue
        for path in sorted(directory.glob("*.app")):
            try:
                resolved = path.resolve()
            except OSError:
                continue
            if resolved in seen:
                continue
            seen.add(resolved)
            targets.append(
                _LaunchTarget(
                    ApplicationCandidate(
                        f"macos-app:{resolved}", path.stem, "インストール済みアプリ"
                    ),
                    command=(opener, "-a", str(resolved)),
                )
            )
    return targets


def _windows_targets() -> list[_LaunchTarget]:
    roots = [
        os.environ.get("APPDATA"),
        os.environ.get("PROGRAMDATA"),
    ]
    targets: list[_LaunchTarget] = []
    seen: set[Path] = set()
    for root in roots:
        if not root:
            continue
        directory = Path(root) / "Microsoft/Windows/Start Menu/Programs"
        if not directory.is_dir():
            continue
        for path in sorted(directory.rglob("*.lnk")):
            try:
                resolved = path.resolve()
            except OSError:
                continue
            if resolved in seen:
                continue
            seen.add(resolved)
            targets.append(
                _LaunchTarget(
                    ApplicationCandidate(
                        f"windows-shortcut:{resolved}", path.stem, "スタートメニュー"
                    ),
                    windows_path=resolved,
                )
            )
    return targets


def _targets() -> list[_LaunchTarget]:
    system = platform.system().lower()
    if system == "linux":
        return _linux_targets()
    if system == "darwin":
        return _macos_targets()
    if system == "windows":
        return _windows_targets()
    return []


def discover_applications() -> list[ApplicationCandidate]:
    return sorted(
        (target.candidate for target in _targets()), key=lambda item: item.name.casefold()
    )


def launch_application(identifier: str) -> None:
    target = next((item for item in _targets() if item.candidate.id == identifier), None)
    if target is None:
        raise ValueError("App not found. Reopen the editor to refresh the list.")
    if target.windows_path is not None:
        os.startfile(str(target.windows_path))  # type: ignore[attr-defined]
        return
    if not target.command:
        raise RuntimeError("No launcher available for this app.")
    subprocess.Popen(list(target.command), start_new_session=True)
