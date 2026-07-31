#!/usr/bin/env python3
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

MINIMUM_PYTHON = (3, 10)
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
    runner: Runner = subprocess.run,
) -> Path:
    if sys.version_info < MINIMUM_PYTHON:
        required = ".".join(map(str, MINIMUM_PYTHON))
        raise RuntimeError(f"Python {required} 以上が必要です。")
    if not (project_root / "pyproject.toml").is_file():
        raise RuntimeError(f"pyproject.tomlが見つかりません: {project_root}")

    migrate_legacy_bootstrap(project_root)
    uv = find_uv(project_root) or bootstrap_uv(project_root, runner=runner)
    command: Sequence[str] = [str(uv), "sync"]
    if not include_dev:
        command = [*command, "--no-dev"]
    runner(command, check=True, cwd=project_root)
    return uv


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Praxisの実行環境を準備します。uvがなければプロジェクト内へ導入します。"
    )
    parser.add_argument(
        "--dev",
        action="store_true",
        help="テスト・Lint用の開発依存関係も同期",
    )
    args = parser.parse_args(argv)
    project_root = Path(__file__).resolve().parent
    try:
        uv = setup_environment(project_root, include_dev=args.dev)
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        parser.exit(1, f"setup: {exc}\n")
    print(f"Praxisのセットアップが完了しました（uv: {uv}）。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
