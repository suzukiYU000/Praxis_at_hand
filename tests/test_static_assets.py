from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "src" / "praxis" / "static"


def test_mobile_and_admin_pages_load(client: TestClient) -> None:
    mobile = client.get("/")
    admin = client.get("/admin")
    assert mobile.status_code == 200
    assert admin.status_code == 200
    assert "workspace" in mobile.text
    assert "プロファイルとワークスペース" in admin.text


def test_frontend_javascript_syntax() -> None:
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is not available")
    for filename in ("boot.js", "mobile.js", "haptics.js", "admin.js", "sw.js"):
        subprocess.run([node, "--check", str(STATIC / filename)], check=True)


def test_frontend_has_no_external_runtime_assets() -> None:
    for path in [
        ROOT / "src" / "praxis" / "templates" / "mobile.html",
        ROOT / "src" / "praxis" / "templates" / "admin.html",
        *STATIC.glob("*.css"),
        *STATIC.glob("*.js"),
    ]:
        text = path.read_text(encoding="utf-8")
        assert "https://" not in text
        assert "http://" not in text


def test_mobile_boot_does_not_depend_on_haptics_loading() -> None:
    mobile = (STATIC / "mobile.js").read_text(encoding="utf-8")
    template = (ROOT / "src" / "praxis" / "templates" / "mobile.html").read_text(
        encoding="utf-8"
    )
    assert "unavailableHaptics" in mobile
    assert "PraxisHaptics?.haptics" in mobile
    assert "/static/boot.js?v=9" in template
    assert "/static/mobile.js?v=15" in template
    assert "/static/haptics.js?v=8" in template
    assert 'defer src="/static/mobile.js?v=15"' in template


def test_haptics_are_decoupled_and_rate_limited() -> None:
    haptics = (STATIC / "haptics.js").read_text(encoding="utf-8")
    mobile = (STATIC / "mobile.js").read_text(encoding="utf-8")
    assert "createRateLimiter" in haptics
    assert "Math.min(20" in haptics
    assert "attachSurface" in haptics
    assert "trusted, direct touch" in haptics
    assert "mobileHaptics.attachSurface(" in mobile
    assert "haptic_frequency_hz" in mobile


def test_trackpad_can_rotate_and_fill_the_viewport() -> None:
    mobile = (STATIC / "mobile.js").read_text(encoding="utf-8")
    mobile_css = (STATIC / "mobile.css").read_text(encoding="utf-8")
    admin = (STATIC / "admin.js").read_text(encoding="utf-8")
    admin_template = (
        ROOT / "src" / "praxis" / "templates" / "admin.html"
    ).read_text(encoding="utf-8")
    assert "rotateTrackpadDelta" in mobile
    assert "data-trackpad-rotate" in mobile
    assert "data-trackpad-maximize" in mobile
    assert "requestAnimationFrame(() => flushPointerMove())" in mobile
    assert "pendingMoveX += dx" in mobile
    assert "state.ws.bufferedAmount < 512" in mobile
    assert "config.interpolation_ms ?? 8" in mobile
    assert "interpolationSlices" in mobile
    assert "移動の補間時間" in admin
    assert "config.inertia_ms ?? 96" in mobile
    assert "reconcileInertia" in mobile
    assert "inertiaPredictedX" in mobile
    assert "途切れ時の慣性時間" in admin
    assert "phone-preview-grid" in admin
    assert "application/x-praxis-component" in admin
    assert "renderComponentIconPicker" in admin
    assert "local_assets?.icons" in admin
    assert "actionPresetPicker" in admin
    assert 'placeholder = "名前・種類で検索"' in admin
    assert "compatibleActionPresets" in admin
    assert "catalog?.accepts_value" in admin
    assert "includeLocalScripts" in admin
    assert "ensureLocalScriptAction" in admin
    assert "revertChanges" in admin
    assert 'id="revertButton"' in admin_template
    assert "/static/admin.js?v=10" in admin_template
    assert "LEGACY_STORAGE_KEY" in mobile
    assert "iconMarkup(component.icon)" in mobile
    assert ".action-tile .tile-icon img" in mobile_css
    assert "const interactionTarget = element" in mobile
    assert '"trackpad_stats"' in mobile
    assert ".touchpad.maximized" in mobile_css
    assert "width: 100vw" in mobile_css
    assert "rotation_degrees" in admin
    assert 'touchpad: "トラックパッド"' in admin


def test_security_headers_are_applied(client) -> None:
    response = client.get("/")
    assert response.status_code == 200
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert "default-src 'self'" in response.headers["content-security-policy"]
    assert response.headers["cache-control"] == "no-store"
    assert client.get("/static/mobile.js").headers["cache-control"] == "no-store"
