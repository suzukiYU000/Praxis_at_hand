from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "src" / "praxis" / "static"


def test_mobile_and_admin_pages_load(client: TestClient, app) -> None:
    token = app.state.runtime.pair_tokens.issue(300)
    mobile = client.get(f"/pair?t={token.value}")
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


def test_service_worker_never_caches_qr_password_urls() -> None:
    service_worker = (STATIC / "sw.js").read_text(encoding="utf-8")
    assert '"/"' not in service_worker
    assert 'url.pathname.startsWith("/static/")' in service_worker
    assert "cache.put" not in service_worker


def test_mobile_boot_does_not_depend_on_haptics_loading() -> None:
    mobile = (STATIC / "mobile.js").read_text(encoding="utf-8")
    template = (ROOT / "src" / "praxis" / "templates" / "mobile.html").read_text(
        encoding="utf-8"
    )
    assert "unavailableHaptics" in mobile
    assert "PraxisHaptics?.haptics" in mobile
    assert "/static/boot.js?v=10" in template
    assert "/static/mobile.css?v=19" in template
    assert "/static/mobile.js?v=46" in template
    assert "/static/haptics.js?v=15" in template
    assert 'defer src="/static/mobile.js?v=46"' in template
    assert 'history.replaceState(null, "", "/mobile")' in mobile
    assert "await resume(null)" in mobile
    assert "new Image" not in (STATIC / "boot.js").read_text(encoding="utf-8")
    assert "/api/info" not in (STATIC / "boot.js").read_text(encoding="utf-8")


def test_haptics_are_decoupled_and_rate_limited() -> None:
    haptics = (STATIC / "haptics.js").read_text(encoding="utf-8")
    mobile = (STATIC / "mobile.js").read_text(encoding="utf-8")
    assert "createRateLimiter" in haptics
    assert "Math.min(20" in haptics
    assert "attachSurface" in haptics
    assert "trusted, direct touch" in haptics
    assert "mobileHaptics.attachSurface(" in mobile
    assert "haptic_frequency_hz" in mobile
    assert "selection: 4" in haptics
    assert "success: 6" in haptics
    assert "diagnostic: 6" in haptics
    assert 'this.mode = "vibration-api"' in haptics
    assert "status()" in haptics
    assert 'case "haptic_test"' in mobile
    assert 'type: "haptic_test_result"' in mobile
    assert 'mobileHaptics.trigger("diagnostic")' in mobile


def test_trackpad_can_rotate_and_fill_the_viewport() -> None:
    mobile = (STATIC / "mobile.js").read_text(encoding="utf-8")
    mobile_css = (STATIC / "mobile.css").read_text(encoding="utf-8")
    admin = (STATIC / "admin.js").read_text(encoding="utf-8")
    admin_css = (STATIC / "admin.css").read_text(encoding="utf-8")
    admin_template = (
        ROOT / "src" / "praxis" / "templates" / "admin.html"
    ).read_text(encoding="utf-8")
    assert "rotateTrackpadDelta" in mobile
    assert "data-trackpad-rotate" in mobile
    assert "data-trackpad-maximize" in mobile
    assert "requestAnimationFrame(() => flushPointerMove())" in mobile
    assert "pendingMoveX += dx" in mobile
    assert "state.ws.bufferedAmount < 512" in mobile
    assert "RTCPeerConnection" not in mobile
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
    assert "/static/admin.css?v=18" in admin_template
    assert "/static/admin.js?v=22" in admin_template
    assert 'name="praxis-admin-token"' in admin_template
    assert 'headers.set("X-Praxis-Admin-Token", adminToken)' in admin
    assert 'id="openShareFolderButton"' in admin_template
    assert "/api/admin/open-share" in admin
    assert 'id="hapticTestButton"' in admin_template
    assert "/api/admin/test-haptics" in admin
    assert ".qr-image[hidden], .qr-placeholder[hidden] { display: none; }" in admin_css
    assert 'id="generateQrButton"' not in admin_template
    assert "function scheduleQrRefresh" in admin
    assert "server.preferred_advertise_host" in admin
    assert "advertise_host: advertiseHost" in admin
    assert 'createElement("button")' in admin
    assert 'tailscale: "Tailscale"' in admin
    assert "item.pairing_eligible !== false" in admin
    assert 'id="addressSelect"' not in admin_template
    assert 'id="pairingMode"' in admin_template
    assert "QRに使う接続先" in admin_template
    assert "state.qrExpiresAt - Date.now()" in admin
    assert "直前のQRも更新後10分間有効" in admin
    assert 'id="pairTtlInput"' not in admin_template
    assert "generateQr();" in admin
    assert "!server.pairing_token_expires_at" in admin
    assert "LEGACY_STORAGE_KEY" in mobile
    assert "iconMarkup(component.icon)" in mobile
    assert ".action-tile .tile-icon img" in mobile_css
    assert "const interactionTarget = element" in mobile
    assert '"trackpad_stats"' in mobile
    assert ".touchpad.maximized" in mobile_css
    assert "width: 100vw" in mobile_css
    assert "rotation_degrees" in admin
    assert 'touchpad: "トラックパッド"' in admin
    assert "let visualRotation = -rotation" in mobile
    assert "visualRotation -= 90" in mobile
    assert 'brand.style.setProperty("--trackpad-brand-rotation"' in mobile
    assert "rotate(var(--trackpad-brand-rotation, 0deg))" in mobile_css


def test_keyboard_uses_native_mobile_input_and_stays_above_the_soft_keyboard() -> None:
    mobile = (STATIC / "mobile.js").read_text(encoding="utf-8")
    mobile_css = (STATIC / "mobile.css").read_text(encoding="utf-8")
    admin = (STATIC / "admin.js").read_text(encoding="utf-8")
    template = (ROOT / "src" / "praxis" / "templates" / "mobile.html").read_text(
        encoding="utf-8"
    )

    assert 'case "keyboard": return renderKeyboard(component)' in mobile
    assert 'type: "keyboard_edit"' in mobile
    assert 'type: "keyboard_activate"' in mobile
    assert 'case "keyboard_value"' in mobile
    assert 'case "keyboard_reset"' in mobile
    assert 'autocomplete="on"' in mobile
    assert 'autocorrect="on"' in mobile
    assert 'spellcheck="true"' in mobile
    assert 'hasPermission("clipboard.write")' in mobile
    assert "keyboardTailEdit" in mobile
    assert 'input.addEventListener("compositionstart"' in mobile
    assert 'input.addEventListener("compositionend"' in mobile
    assert "if (input._composing || event?.isComposing)" in mobile
    assert 'status.textContent = "変換中"' in mobile
    assert 'status.textContent = "同期中…"' in mobile
    assert "KEYBOARD_SYNC_TIMEOUT_MS" in mobile
    assert "KEYBOARD_EDIT_BATCH_MS" in mobile
    assert "KEYBOARD_ACK_TIMEOUT_MS" in mobile
    assert 'case "keyboard_edit_applied"' in mobile
    assert "base_state_version" in mobile
    assert "keyboard_sync_protocol" in mobile
    assert "ACK-less legacy mode" in mobile
    assert "PCから不正な同期応答" not in mobile
    assert 'message.source === "desktop"' in mobile
    assert 'class="keyboard-resync"' in mobile
    assert "resetKeyboardSession(input)" in mobile
    assert "state.keyboardViewportWasReduced" in mobile
    assert "window.visualViewport?.height" in mobile
    assert ".mobile-body.keyboard-active .mobile-header" in mobile_css
    assert "var(--app-viewport-height" in mobile_css
    assert "interactive-widget=resizes-content" in template
    assert '"input.keyboard": "キーボード入力"' in admin


def test_trackpad_brand_and_background_animation_are_lightweight() -> None:
    mobile = (STATIC / "mobile.js").read_text(encoding="utf-8")
    mobile_css = (STATIC / "mobile.css").read_text(encoding="utf-8")

    assert 'class="touchpad-brand"' in mobile
    assert '/static/praxis-trackpad-mark.png?v=2' in mobile
    assert "1本指" not in mobile
    assert "2本指" not in mobile
    assert ".touchpad.maximized.dragging" in mobile_css
    assert "var(--accent-soft)" not in mobile_css.split(".touchpad.dragging", 1)[1].split("}", 1)[0]
    assert "@keyframes trackpad-ambient-drift" in mobile_css
    assert "translate3d(" in mobile_css
    assert "animation: none !important" in mobile_css
    assert "canvas" not in mobile.lower()


def test_brand_assets_are_used_across_the_app() -> None:
    mobile_template = (
        ROOT / "src" / "praxis" / "templates" / "mobile.html"
    ).read_text(encoding="utf-8")
    admin_template = (
        ROOT / "src" / "praxis" / "templates" / "admin.html"
    ).read_text(encoding="utf-8")
    pair_start = (
        ROOT / "src" / "praxis" / "templates" / "pair_start.html"
    ).read_text(encoding="utf-8")
    pair_required = (
        ROOT / "src" / "praxis" / "templates" / "pair_required.html"
    ).read_text(encoding="utf-8")

    for filename in (
        "favicon.ico",
        "icon-192.png",
        "icon-512.png",
        "praxis-trackpad-mark.png",
        "praxis-wordmark-black.png",
        "praxis-wordmark-white.png",
    ):
        assert (STATIC / filename).is_file()

    assert "/static/praxis-wordmark-black.png?v=1" in admin_template
    assert "/static/praxis-wordmark-white.png?v=1" in admin_template
    assert "/static/icon-192.png?v=2" in mobile_template
    assert "/static/icon-192.png?v=2" in pair_start
    assert "/static/icon-192.png?v=2" in pair_required


def test_volume_controls_require_an_intentional_completed_gesture() -> None:
    mobile = (STATIC / "mobile.js").read_text(encoding="utf-8")

    assert 'touchAction: "pan-y"' in mobile
    assert "Math.hypot(dx, dy) < 8" in mobile
    assert "if (Math.abs(event.clientY - startY) < 8) return" in mobile
    assert "if (!stateKey) sendValue(input.value)" in mobile
    assert "if (!stateKey) sendDial(value)" in mobile
    assert "if (commit && adjusting)" in mobile
    assert 'pointercancel", (event) => finish(event, false)' in mobile


def test_volume_controls_share_one_displayed_value() -> None:
    mobile = (STATIC / "mobile.js").read_text(encoding="utf-8")

    assert "function syncSharedControlValue(stateKey, value, sourceCard)" in mobile
    assert 'card._setStateValue?.(volume)' in mobile
    assert "card._setStateValue = setDisplayedValue" in mobile
    assert "syncSharedControlValue(stateKey, Number(input.value), card)" in mobile
    assert "syncSharedControlValue(stateKey, value, card)" in mobile


def test_action_buttons_show_results_and_never_queue_taps() -> None:
    mobile = (STATIC / "mobile.js").read_text(encoding="utf-8")
    mobile_css = (STATIC / "mobile.css").read_text(encoding="utf-8")

    assert 'preset.action_type.startsWith("audio.") ? "volume" : null' in mobile
    assert "if (state.buttonActionRequestId ||" in mobile
    assert "if (options.buttonAction && state.buttonActionRequestId) return null" in mobile
    assert "state.buttonActionRequestId = requestId" in mobile
    assert "button.disabled = true" in mobile
    assert 'settleAllActionRequests("error")' in mobile
    assert 'element.classList.add(`result-${outcome}`)' in mobile
    assert ".action-tile.pending { pointer-events: none" in mobile_css
    assert ".action-tile.result-success .tile-result::before" in mobile_css
    assert ".action-tile.result-error .tile-result::before" in mobile_css


def test_recording_button_shows_active_state_and_elapsed_time() -> None:
    mobile = (STATIC / "mobile.js").read_text(encoding="utf-8")
    mobile_css = (STATIC / "mobile.css").read_text(encoding="utf-8")

    assert "syncRecordingClock(pcState.recording, pcState.recording_elapsed_ms)" in mobile
    assert "state.recordingStartedAt = Date.now() - elapsedMs" in mobile
    assert "setInterval(updateRecordingIndicators, 1000)" in mobile
    assert "formatRecordingElapsed" in mobile
    assert "録画中 ${elapsed}" in mobile
    assert 'stopping ? "停止確認中…" : "開始確認中…"' in mobile
    assert ".action-tile.recording-confirming" in mobile_css
    assert ".action-tile.recording-active" in mobile_css
    assert "@keyframes recording-pulse" in mobile_css


def test_connection_state_is_always_visible_in_the_header() -> None:
    mobile = (STATIC / "mobile.js").read_text(encoding="utf-8")
    mobile_css = (STATIC / "mobile.css").read_text(encoding="utf-8")
    template = (ROOT / "src" / "praxis" / "templates" / "mobile.html").read_text(
        encoding="utf-8"
    )

    assert 'id="connectionStatus"' in template
    assert "function setConnectionStatus(connectionState)" in mobile
    assert 'connected: "接続済み"' in mobile
    assert 'connecting: "接続しています…"' in mobile
    assert 'reconnecting: "再接続しています…"' in mobile
    assert 'setConnectionStatus("reconnecting")' in mobile
    assert '.connection-status[data-state="connected"]' in mobile_css
    assert ".connection-dot.reconnecting" in mobile_css


def test_transient_network_failures_time_out_and_retry_with_backoff() -> None:
    mobile = (STATIC / "mobile.js").read_text(encoding="utf-8")

    assert "const API_TIMEOUT_MS = 5000" in mobile
    assert "const WS_CONNECT_TIMEOUT_MS = 5000" in mobile
    assert "const HEARTBEAT_TIMEOUT_MS = 26000" in mobile
    assert "let bootstrapReceived = bootstrapped" in mobile
    assert "!bootstrapReceived" in mobile
    assert 'message.type === "bootstrap"' in mobile
    assert "if (!state.sessionToken) return" in mobile
    assert "if (payload.bootstrap) applyBootstrap(payload.bootstrap)" in mobile
    assert '&bootstrapped=${bootstrapped ? "1" : "0"}' in mobile
    assert 'ws.close(4002, "Heartbeat timeout")' in mobile
    assert "function scheduleReconnect(delay = null)" in mobile
    assert "Math.min(5000" in mobile
    assert "state.reconnectInFlight" in mobile
    assert "この画面のまま自動的に再試行します" in mobile
    assert "if (!state.credentials && hasPairToken) initialize()" in mobile


def test_admin_warns_when_network_interfaces_share_a_subnet() -> None:
    admin = (STATIC / "admin.js").read_text(encoding="utf-8")
    admin_css = (STATIC / "admin.css").read_text(encoding="utf-8")
    template = (ROOT / "src" / "praxis" / "templates" / "admin.html").read_text(
        encoding="utf-8"
    )

    assert 'id="networkRouteWarning"' in template
    assert "item.conflicting_interfaces" in admin
    assert "item.route_preferred" in admin
    assert "OSの返信は" in admin
    assert "OS返信" in admin
    assert ".network-route-warning" in admin_css


def test_admin_exposes_safe_restart_and_shutdown_controls() -> None:
    admin = (STATIC / "admin.js").read_text(encoding="utf-8")
    admin_css = (STATIC / "admin.css").read_text(encoding="utf-8")
    template = (ROOT / "src" / "praxis" / "templates" / "admin.html").read_text(
        encoding="utf-8"
    )

    assert 'id="runtimeBuild"' in template
    assert 'id="restartButton"' in template
    assert 'id="shutdownButton"' in template
    assert 'id="quickShutdownButton"' in template
    assert 'id="lifecycleOverlay"' in template
    assert 'api("/api/admin/lifecycle"' in admin
    assert '$("#quickShutdownButton").addEventListener' in admin
    assert "previousInstanceId" in admin
    assert 'location.replace("/admin")' in admin
    assert "restart-required" in admin
    assert ".lifecycle-overlay" in admin_css


def test_tap_action_buttons_reject_long_touch_gestures() -> None:
    mobile = (STATIC / "mobile.js").read_text(encoding="utf-8")
    mobile_css = (STATIC / "mobile.css").read_text(encoding="utf-8")

    assert "else attachIntentionalTap(button, invoke)" in mobile
    assert "const rejectAfterMs = 600" in mobile
    assert 'event.pointerType !== "touch" && event.pointerType !== "pen"' in mobile
    assert "performance.now() < suppressClickUntil" in mobile
    assert 'button.classList.add("tap-rejected")' in mobile
    assert "長押しだったため実行しませんでした。" not in mobile
    assert "@keyframes tap-rejected" in mobile_css
    assert ".action-tile.tap-rejected" in mobile_css
    assert 'if (interaction === "long_press") attachLongPress(button, invoke)' in mobile


def test_file_download_buttons_show_loading_and_completion() -> None:
    mobile = (STATIC / "mobile.js").read_text(encoding="utf-8")
    mobile_css = (STATIC / "mobile.css").read_text(encoding="utf-8")

    assert "function setTransferButtonBusy" in mobile
    assert 'setTransferButtonBusy(button, true, "取得中…")' in mobile
    assert 'button.textContent = "取得完了 ✓"' in mobile
    assert 'button.textContent = "取得失敗 ×"' in mobile
    assert ".file-row button.busy:disabled" in mobile_css


def test_dynamic_parameters_have_help_bubbles() -> None:
    admin = (STATIC / "admin.js").read_text(encoding="utf-8")
    admin_css = (STATIC / "admin.css").read_text(encoding="utf-8")

    assert "const componentParameterHelp" in admin
    assert '"touchpad.interpolation_ms"' in admin
    assert '"touchpad.inertia_ms"' in admin
    assert "function parameterHelp(message)" in admin
    assert 'button.textContent = "?"' in admin
    assert 'bubble.setAttribute("role", "tooltip")' in admin
    assert ".parameter-help-bubble" in admin_css


def test_security_headers_are_applied(client) -> None:
    response = client.get("/")
    assert response.status_code == 401
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert "default-src 'self'" in response.headers["content-security-policy"]
    assert response.headers["cache-control"] == "no-store"
    unversioned = client.get("/static/mobile.js")
    assert unversioned.headers["cache-control"] == "public, max-age=0, must-revalidate"
    versioned = client.get(
        "/static/mobile.js?v=46",
        headers={"Accept-Encoding": "gzip"},
    )
    assert versioned.headers["cache-control"] == "public, max-age=31536000, immutable"
    assert versioned.headers["content-encoding"] == "gzip"
