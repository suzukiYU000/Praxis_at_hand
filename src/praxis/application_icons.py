"""Small cached native-client artwork, resolved only from installed Linux entries."""
from __future__ import annotations

import base64
import configparser
import io
import platform
from functools import lru_cache
from pathlib import Path

from PIL import Image

from .applications import _linux_application_directories


@lru_cache(maxsize=128)
def application_icon(identifier: str) -> str | None:
    if platform.system() != 'Linux' or not identifier.startswith('linux-desktop:'):
        return None
    name = identifier.removeprefix('linux-desktop:')
    if Path(name).name != name or not name.endswith('.desktop'):
        return None
    for folder in _linux_application_directories():
        desktop = folder / name
        if not desktop.is_file():
            continue
        parser = configparser.ConfigParser(interpolation=None, strict=False)
        try:
            parser.read(desktop, encoding='utf-8')
            icon = parser['Desktop Entry'].get('Icon', '')
        except (OSError, UnicodeError, KeyError, configparser.Error):
            continue
        candidates: list[Path] = []
        if icon.startswith('/'):
            candidates.append(Path(icon))
        elif icon and Path(icon).name == icon:
            for root in [Path.home()/'.local/share', Path('/usr/share')]:
                for size in ['64x64', '48x48', '128x128', '256x256']:
                    candidates.append(root/'icons/hicolor'/size/'apps'/f'{icon.removesuffix(".png")}.png')
                candidates.append(root/'pixmaps'/f'{icon.removesuffix(".png")}.png')
        for candidate in candidates:
            if candidate.suffix.lower() not in {'.png', '.webp', '.jpg', '.jpeg'}:
                continue
            try:
                if candidate.stat().st_size > 2 * 1024 * 1024:
                    continue
                with Image.open(candidate) as image:
                    if image.width * image.height > 2048 * 2048:
                        continue
                    image.thumbnail((32, 32))
                    output = io.BytesIO()
                    image.convert('RGBA').save(output, format='PNG')
                    if output.tell() <= 2500:
                        return base64.b64encode(output.getvalue()).decode('ascii')
            except (OSError, ValueError):
                continue
        return None
    return None
