"""Locate uv or install it in this checkout without changing system Python."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

BOOTSTRAP_DIRECTORY = ".praxis-bootstrap"
UV_REQUIREMENT = "uv>=0.8,<1"
Runner = Callable[..., subprocess.CompletedProcess[str]]


def uv_executable_name() -> str:
    return "uv.exe" if os.name == "nt" else "uv"


def bootstrap_uv_path(project_root: Path) -> Path:
    scripts_directory = "Scripts" if os.name == "nt" else "bin"
    return project_root / BOOTSTRAP_DIRECTORY / scripts_directory / uv_executable_name()


def bootstrap_python_path(project_root: Path) -> Path:
    if os.name == "nt":
        return project_root / BOOTSTRAP_DIRECTORY / "Scripts" / "python.exe"
    return project_root / BOOTSTRAP_DIRECTORY / "bin" / "python"


def find_uv(project_root: Path) -> Path | None:
    if discovered := shutil.which("uv"):
        return Path(discovered)
    bundled = bootstrap_uv_path(project_root)
    return bundled if bundled.is_file() else None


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
