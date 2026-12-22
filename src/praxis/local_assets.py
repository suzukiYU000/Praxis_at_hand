from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

from PIL import Image, UnidentifiedImageError
from platformdirs import user_data_dir

ICON_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}
MAX_ICON_BYTES = 2 * 1024 * 1024
MAX_SCRIPT_BYTES = 512 * 1024


def asset_root() -> Path:
    legacy_environment_name = "LOCAL" + "DECK_ASSETS_DIR"
    configured = os.environ.get("PRAXIS_ASSETS_DIR") or os.environ.get(
        legacy_environment_name
    )
    if configured:
        return Path(configured).expanduser()
    if getattr(sys, "frozen", False):
        return Path(user_data_dir("Praxis", "Praxis")) / "local_assets"
    return Path(__file__).resolve().parents[2] / "local_assets"


def icon_directory() -> Path:
    return asset_root() / "icons"


def script_directory() -> Path:
    return asset_root() / "scripts"


def ensure_local_asset_directories() -> None:
    icon_directory().mkdir(parents=True, exist_ok=True)
    script_directory().mkdir(parents=True, exist_ok=True)


def _safe_child(directory: Path, filename: str) -> Path | None:
    if not filename or Path(filename).name != filename or "\x00" in filename:
        return None
    target = (directory / filename).resolve()
    try:
        target.relative_to(directory.resolve())
    except ValueError:
        return None
    return target


def resolve_icon(filename: str) -> Path | None:
    target = _safe_child(icon_directory(), filename)
    if target is None or target.suffix.lower() not in ICON_EXTENSIONS or not target.is_file():
        return None
    try:
        if target.stat().st_size > MAX_ICON_BYTES:
            return None
    except OSError:
        return None
    return target


def resolve_script(reference: str) -> Path | None:
    prefix = "local-script:"
    if not reference.startswith(prefix):
        return None
    target = _safe_child(script_directory(), reference.removeprefix(prefix))
    if target is None or target.suffix.lower() != ".sh" or not target.is_file():
        return None
    try:
        if target.stat().st_size > MAX_SCRIPT_BYTES:
            return None
    except OSError:
        return None
    return target


def list_icons() -> list[dict[str, Any]]:
    ensure_local_asset_directories()
    items: list[dict[str, Any]] = []
    for path in sorted(icon_directory().iterdir(), key=lambda item: item.name.casefold()):
        target = resolve_icon(path.name)
        if target is None:
            continue
        try:
            with Image.open(target) as image:
                width, height = image.size
                image.verify()
            if not (32 <= width <= 2048 and 32 <= height <= 2048):
                continue
        except (OSError, UnidentifiedImageError):
            continue
        items.append(
            {
                "id": f"asset:{target.name}",
                "name": target.name,
                "url": f"/user-icons/{target.name}",
                "width": width,
                "height": height,
            }
        )
    return items


def _script_metadata(path: Path) -> dict[str, Any]:
    try:
        lines = path.read_text(encoding="utf-8", errors="replace")[:8192].splitlines()[:30]
    except OSError:
        return {}
    metadata: dict[str, Any] = {}
    keys = {
        "name": "name",
        "run-in-terminal": "run_in_terminal",
        "keep-terminal-open": "keep_terminal_open",
    }
    legacy_prefix = "# " + "local" + "deck-"
    for line in lines:
        prefix = next(
            (candidate for candidate in ("# praxis-", legacy_prefix) if line.startswith(candidate)),
            None,
        )
        if prefix is None or ":" not in line:
            continue
        key, value = line.removeprefix(prefix).split(":", 1)
        output_key = keys.get(key.strip().lower())
        if output_key == "name" and (name := value.strip()[:100]):
            metadata[output_key] = name
        elif output_key in {"run_in_terminal", "keep_terminal_open"}:
            metadata[output_key] = value.strip().lower() in {"1", "true", "yes", "on"}
    return metadata


def list_scripts() -> list[dict[str, Any]]:
    ensure_local_asset_directories()
    items = []
    for path in sorted(script_directory().iterdir(), key=lambda item: item.name.casefold()):
        reference = f"local-script:{path.name}"
        if resolve_script(reference) is not None:
            metadata = _script_metadata(path)
            items.append({"id": reference, "name": metadata.pop("name", path.name), **metadata})
    return items


def asset_payload() -> dict[str, Any]:
    return {
        "icon_directory": str(icon_directory()),
        "script_directory": str(script_directory()),
        "icons": list_icons(),
        "scripts": list_scripts(),
    }
