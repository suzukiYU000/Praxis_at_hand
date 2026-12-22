from __future__ import annotations

import os
import platform
import shutil
import subprocess
from collections.abc import Mapping
from pathlib import Path
from typing import Any


class PathOpenUnavailableError(RuntimeError):
    """Raised when this OS cannot open a path in a graphical file manager."""


def path_open_support(
    *,
    system: str | None = None,
    environ: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    target_system = (system or platform.system()).lower()
    environment = os.environ if environ is None else environ

    if target_system == "windows":
        return {"supported": True, "reason": "", "quality": "observed"}
    if target_system == "darwin":
        supported = bool(shutil.which("open"))
        return {
            "supported": supported,
            "reason": "macOS open command unavailable." if not supported else "",
            "quality": "observed",
        }
    if target_system == "linux":
        opener = shutil.which("xdg-open") or shutil.which("gio")
        has_desktop = any(
            environment.get(name) for name in ("DISPLAY", "WAYLAND_DISPLAY", "MIR_SOCKET")
        )
        if not opener:
            reason = "Install xdg-open or gio to open folders."
        elif not has_desktop:
            reason = "Linux desktop session unavailable."
        else:
            reason = ""
        return {
            "supported": bool(opener and has_desktop),
            "reason": reason,
            "quality": "best_effort",
        }
    return {
        "supported": False,
        "reason": f"{target_system or 'unknown'} does not support opening folders.",
        "quality": "unsupported",
    }


def open_path(path: Path, *, system: str | None = None) -> None:
    """Open a file or directory without keeping a child process attached to Praxis."""
    target = Path(path)
    if not target.exists():
        raise FileNotFoundError(target)

    target_system = (system or platform.system()).lower()
    support = path_open_support(system=target_system)
    if not support["supported"]:
        raise PathOpenUnavailableError(str(support["reason"]))

    if target_system == "windows":
        try:
            os.startfile(str(target))  # type: ignore[attr-defined]
        except AttributeError as exc:
            raise PathOpenUnavailableError("Windows File Explorer unavailable.") from exc
        return

    if target_system == "darwin":
        command = [shutil.which("open") or "open", str(target)]
    else:
        opener = shutil.which("xdg-open") or shutil.which("gio")
        if not opener:
            raise PathOpenUnavailableError(
                "Install xdg-open or gio to open folders."
            )
        command = (
            [opener, "open", str(target)]
            if Path(opener).name == "gio"
            else [opener, str(target)]
        )

    process = subprocess.Popen(
        command,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        text=True,
        start_new_session=True,
    )
    try:
        return_code = process.wait(timeout=0.75)
    except subprocess.TimeoutExpired:
        return
    if return_code:
        raise OSError(f"File manager exit code: {return_code}")
