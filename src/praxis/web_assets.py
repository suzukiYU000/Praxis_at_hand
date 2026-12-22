"""Locate the single web source tree, or its bundled distribution copy."""
from pathlib import Path

_PACKAGE = Path(__file__).resolve().parent
_SOURCE = _PACKAGE.parent.parent / "apps" / "web"
WEB_ROOT = _SOURCE if (_SOURCE / "static").is_dir() else _PACKAGE
STATIC_DIR = WEB_ROOT / "static"
TEMPLATE_DIR = WEB_ROOT / "templates"
