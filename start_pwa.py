#!/usr/bin/env python3
"""Start only the self-hosted phone app from a fresh checkout."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.request import urlopen

SOURCE_MANIFEST = "PWA-SHA256.json"


def verify_distribution(root: Path) -> None:
    """Detect accidental changes to the exported files, including on ZIP installs."""
    manifest = root / SOURCE_MANIFEST
    try:
        if manifest.is_symlink():
            raise ValueError
        expected = json.loads(manifest.read_text(encoding="utf-8"))
        if not isinstance(expected, dict) or not {
            "start_pwa.py",
            "uv.lock",
            "pyproject.toml",
            "scripts/phone_setup.py",
            "src/praxis/app.py",
            "AGENTS.md",
        }.issubset(expected):
            raise ValueError
        for relative, digest in expected.items():
            path = root / relative
            if (
                not path.is_relative_to(root)
                or ".." in path.parts
                or path.resolve(strict=True) != path
                or not path.is_file()
                or hashlib.sha256(path.read_bytes()).hexdigest() != digest
            ):
                raise ValueError
    except (ValueError, OSError, RuntimeError) as exc:
        raise SystemExit(
            "Praxis source check failed. Keep this folder unchanged and use a new, trusted "
            "clone. Do not regenerate the manifest during setup."
        ) from exc
    print(f"Source check passed ({len(expected)} files).", flush=True)


def bootstrap_without_ensurepip(root: Path) -> Path:
    """Some Linux distributions ship venv without its bundled pip."""
    from scripts.uv_bootstrap import (
        BOOTSTRAP_DIRECTORY,
        UV_REQUIREMENT,
        bootstrap_python_path,
        bootstrap_uv_path,
    )

    subprocess.run(
        [sys.executable, "-m", "venv", "--without-pip", str(root / BOOTSTRAP_DIRECTORY)],
        check=True,
    )
    url = (
        "https://files.pythonhosted.org/packages/81/58/"
        "267b69da183283de67d6f1567dca30b7725f556a5a96451a096e426097e4/pip-26.3.1-py3-none-any.whl"
    )
    digest = "5a08f47025d7d2502ca1434017098ba9ad26ab253cbfde8065aa4accc0d22afb"
    print("Preparing uv for this checkout...", flush=True)
    with tempfile.TemporaryDirectory() as temp:
        with urlopen(url, timeout=30) as response:
            wheel = response.read(3_000_000)
        if hashlib.sha256(wheel).hexdigest() != digest:
            raise RuntimeError("Could not verify the pip wheel.")
        path = Path(temp) / "pip.whl"
        path.write_bytes(wheel)
        subprocess.run(
            [
                str(bootstrap_python_path(root)),
                "-m",
                "pip",
                "install",
                "--disable-pip-version-check",
                "--only-binary=:all:",
                UV_REQUIREMENT,
            ],
            env=dict(os.environ, PYTHONPATH=str(path)),
            cwd=temp,
            check=True,
        )
    return bootstrap_uv_path(root)


def main() -> int:
    if sys.version_info < (3, 10):  # noqa: UP036 - checked before project installation
        raise SystemExit("Praxis needs Python 3.10 or later.")
    root = Path(__file__).resolve().parent
    args = sys.argv[1:]
    if "--verify-only" in args or "--check" in args:
        if args not in (["--verify-only"], ["--check"]):
            raise SystemExit("Use --verify-only or --check on its own.")
    # The development tree has a source exporter. Published snapshots do not.
    if (root / SOURCE_MANIFEST).exists() or not (root / "scripts/build_pwa_source.py").is_file():
        verify_distribution(root)
    elif args == ["--verify-only"]:
        raise SystemExit("No release manifest in this development checkout.")
    if args == ["--verify-only"]:
        return 0

    from scripts.uv_bootstrap import bootstrap_uv, find_uv

    try:
        uv = find_uv(root)
        if not uv:
            uv = (
                bootstrap_uv(root)
                if importlib.util.find_spec("ensurepip")
                else bootstrap_without_ensurepip(root)
            )
    except (OSError, RuntimeError, subprocess.CalledProcessError) as exc:
        raise SystemExit(f"Setup failed. Install uv or enable Python venv. {exc}") from exc
    env = dict(os.environ, UV_PROJECT_ENVIRONMENT=str(root / ".praxis-pwa-env"))
    env.pop("VIRTUAL_ENV", None)
    sync = [str(uv), "sync", "--frozen", "--no-dev"]
    if (
        sys.platform == "linux"
        and env.get("PYNPUT_BACKEND_KEYBOARD", env.get("PYNPUT_BACKEND")) != "uinput"
    ):
        # On X11 pynput uses python-xlib. Its alternate uinput backend needs
        # evdev and a C compiler, which stock Ubuntu desktops may not have.
        sync += ["--no-install-package", "evdev"]
    result = subprocess.run(sync, cwd=root, env=env)
    if result.returncode:
        return result.returncode
    python = root / ".praxis-pwa-env" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    command = [str(python), "-m", "scripts.phone_setup", "--pwa-only", *args]
    if os.name == "posix":
        os.chdir(root)
        os.execve(python, command, env)
    try:
        return subprocess.call(command, cwd=root, env=env)
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
