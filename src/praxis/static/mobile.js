globalThis.PraxisBoot?.mark("mobile_started");

const unavailableHaptics = Object.freeze({
  trigger() { return false; },
  status() { return Object.freeze({ supported: false, mode: "none" }); },
  attach() {},
  attachSurface() { return null; },
  cancel() {},
});
const mobileHaptics = globalThis.PraxisHaptics?.haptics || unavailableHaptics;
const createHapticRateLimiter =
  globalThis.PraxisHaptics?.createRateLimiter ||
  (() => Object.freeze({ trigger() { return false; }, reset() {} }));
const STORAGE_KEY = "praxis.device.v1";
const LEGACY_STORAGE_KEY = ["local", "deck.device.v1"].join("");
const API_TIMEOUT_MS = 5000;
const WS_CONNECT_TIMEOUT_MS = 5000;
const HEARTBEAT_INTERVAL_MS = 10000;
const HEARTBEAT_TIMEOUT_MS = 26000;
const KEYBOARD_SYNC_TIMEOUT_MS = 5000;
const KEYBOARD_EDIT_BATCH_MS = 32;
const KEYBOARD_ACK_TIMEOUT_MS = 4000;
const graphemeSegmenter = typeof Intl?.Segmenter === "function"
  ? new Intl.Segmenter(undefined, { granularity: "grapheme" })
  : null;

const state = {
  credentials: null,
  sessionToken: null,
  bootstrap: null,
  ws: null,
  reconnectTimer: null,
  heartbeatTimer: null,
  wsConnectTimer: null,
  reconnectAttempt: 0,
  reconnectInFlight: false,
  lastServerMessageAt: 0,
  activeWorkspaceId: null,
  feedback: [],
  pending: new Map(),
  actionRequests: new Map(),
  latestStateRequest: new Map(),
  buttonActionRequestId: null,
  recordingStartedAt: null,
  recordingTimer: null,
  visible: !document.hidden,
  sensorStops: new Map(),
  activeKeyboardInput: null,
  activeKeyboardSessionId: null,
  activeKeyboardComponentId: null,
  keyboardViewportBaseline: 0,
  keyboardViewportWasReduced: false,
};

const $ = (selector) => document.querySelector(selector);
const workspaceEl = $("#workspace");
const tabsEl = $("#workspaceTabs");
const connectionScreen = $("#connectionScreen");
const connectionTitle = $("#connectionTitle");
const connectionMessage = $("#connectionMessage");
const connectionStatus = $("#connectionStatus");
const retryButton = $("#retryButton");
const forgetButton = $("#forgetButton");
const profileDialog = $("#profileDialog");
const questionDialog = $("#questionDialog");

function syncVisibleViewport() {
  const height = window.visualViewport?.height || window.innerHeight;
  document.documentElement.style.setProperty("--app-viewport-height", `${Math.round(height)}px`);
  const input = state.activeKeyboardInput;
  if (input && document.activeElement === input) {
    const baseline = state.keyboardViewportBaseline || height;
    if (height < baseline - 80) state.keyboardViewportWasReduced = true;
    if (state.keyboardViewportWasReduced && height >= baseline - 40) {
      resetKeyboardSession(input, { blur: true });
      return;
    }
    requestAnimationFrame(() => input.scrollIntoView({ block: "nearest" }));
  }
}

syncVisibleViewport();
window.visualViewport?.addEventListener("resize", syncVisibleViewport);
window.visualViewport?.addEventListener("scroll", syncVisibleViewport);
window.addEventListener("resize", syncVisibleViewport);

function uid(prefix = "req") {
  if (globalThis.crypto?.randomUUID) return `${prefix}_${crypto.randomUUID()}`;
  return `${prefix}_${Date.now()}_${Math.random().toString(16).slice(2)}`;
}

function loadCredentials() {
  try {
    const current = localStorage.getItem(STORAGE_KEY);
    const legacy = current ? null : localStorage.getItem(LEGACY_STORAGE_KEY);
    const credentials = JSON.parse(current || legacy || "null");
    if (credentials && legacy) {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(credentials));
      localStorage.removeItem(LEGACY_STORAGE_KEY);
    }
    return credentials;
  } catch {
    return null;
  }
}

function saveCredentials(credentials) {
  state.credentials = credentials;
  localStorage.setItem(STORAGE_KEY, JSON.stringify(credentials));
}

function clearCredentials() {
  state.credentials = null;
  state.sessionToken = null;
  localStorage.removeItem(STORAGE_KEY);
  localStorage.removeItem(LEGACY_STORAGE_KEY);
}

function platformName() {
  const ua = navigator.userAgent;
  if (/iPhone|iPad|iPod/i.test(ua)) return "iPhone / iPad";
  if (/Android/i.test(ua)) return "Android";
  return navigator.platform || "Mobile browser";
}

function deviceName() {
  if (/iPhone/i.test(navigator.userAgent)) return "iPhone";
  if (/iPad/i.test(navigator.userAgent)) return "iPad";
  if (/Android/i.test(navigator.userAgent)) return "Android端末";
  return "モバイル端末";
}

async function api(path, options = {}) {
  const headers = new Headers(options.headers || {});
  if (state.sessionToken) headers.set("Authorization", `Bearer ${state.sessionToken}`);
  if (options.body && !(options.body instanceof FormData) && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), API_TIMEOUT_MS);
  let response;
  try {
    response = await fetch(path, { ...options, headers, signal: controller.signal });
  } catch (error) {
    if (controller.signal.aborted) {
      const timeoutError = new Error("PCから8秒以内に応答がありませんでした。");
      timeoutError.code = "timeout";
      throw timeoutError;
    }
    throw error;
  } finally {
    clearTimeout(timeout);
  }
  if (!response.ok) {
    let message = `HTTP ${response.status}`;
    try {
      const payload = await response.json();
      message = payload.detail || payload.message || message;
    } catch {}
    const error = new Error(message);
    error.status = response.status;
    throw error;
  }
  const type = response.headers.get("content-type") || "";
  return type.includes("application/json") ? response.json() : response;
}

async function resume(pairToken) {
  if (!state.credentials?.device_id || !state.credentials?.device_secret) return false;
  const request = {
    device_id: state.credentials.device_id,
    device_secret: state.credentials.device_secret,
  };
  if (pairToken) request.pair_token = pairToken;
  const payload = await api("/api/resume", {
    method: "POST",
    body: JSON.stringify(request),
  });
  state.sessionToken = payload.session_token;
  if (payload.bootstrap) applyBootstrap(payload.bootstrap);
  return true;
}

async function pair(pairToken) {
  const payload = await api("/api/pair", {
    method: "POST",
    body: JSON.stringify({
      pair_token: pairToken,
      device_name: deviceName(),
      platform: platformName(),
      user_agent: navigator.userAgent,
    }),
  });
  state.sessionToken = payload.session_token;
  if (payload.bootstrap) applyBootstrap(payload.bootstrap);
  saveCredentials({
    device_id: payload.device_id,
    device_secret: payload.device_secret,
    server_name: location.host,
  });
}

function setConnectionStatus(connectionState) {
  const labels = {
    connected: "接続済み",
    connecting: "接続しています…",
    reconnecting: "再接続しています…",
    disconnected: "切断",
  };
  const nextState = labels[connectionState] ? connectionState : "disconnected";
  connectionStatus.textContent = labels[nextState];
  connectionStatus.dataset.state = nextState;
  const dot = $("#connectionDot");
  dot.classList.toggle("connected", nextState === "connected");
  dot.classList.toggle("reconnecting", nextState === "connecting" || nextState === "reconnecting");
}

function showConnection(title, message, { retry = false, forget = false, connectionState = "disconnected" } = {}) {
  connectionTitle.textContent = title;
  connectionMessage.textContent = message;
  retryButton.hidden = !retry;
  forgetButton.hidden = !forget;
  connectionScreen.classList.remove("hidden");
  setConnectionStatus(connectionState);
}

function hideConnection(connectionState = "connected") {
  connectionScreen.classList.add("hidden");
  setConnectionStatus(connectionState);
}

async function initialize() {
  globalThis.PraxisBoot?.mark("initialize_started");
  showConnection("PCへ接続しています", "利用可能な通信経路を確認しています。", { connectionState: "connecting" });
  state.credentials = loadCredentials();
  const pairToken = new URLSearchParams(location.search).get("t");
  try {
    let resumed = false;
    if (state.credentials) {
      try {
        resumed = await resume(pairToken);
      } catch {
        resumed = false;
      }
    }
    if (!resumed) {
      if (!pairToken) {
        showConnection("ペアリングが必要です", "PCのPraxis設定画面に表示されたQRコードを読み取ってください。", { retry: true, forget: Boolean(state.credentials) });
        return;
      }
      globalThis.PraxisBoot?.mark("pair_request");
      await pair(pairToken);
      globalThis.PraxisBoot?.mark("pair_complete");
    }
    history.replaceState(null, "", "/mobile");
    if (!state.bootstrap) {
      const bootstrap = await api("/api/mobile/bootstrap");
      applyBootstrap(bootstrap);
    }
    globalThis.PraxisBoot?.mark("bootstrap_complete");
    connectWebSocket();
  } catch (error) {
    showConnection("接続できませんでした", String(error.message || error), { retry: true, forget: Boolean(state.credentials) });
  }
}

function applyBootstrap(payload) {
  state.bootstrap = payload;
  $("#serverName").textContent = payload.server.name;
  const activeProfile = currentProfile();
  if (!activeProfile && payload.profiles.length) {
    payload.device.active_profile_id = payload.profiles[0].id;
  }
  const workspaceIds = currentProfile()?.workspaces.map((item) => item.id) || [];
  if (!workspaceIds.includes(state.activeWorkspaceId)) state.activeWorkspaceId = workspaceIds[0] || null;
  renderAll();
  hideConnection(state.ws?.readyState === WebSocket.OPEN ? "connected" : "connecting");
}

function currentProfile() {
  if (!state.bootstrap) return null;
  return state.bootstrap.profiles.find((item) => item.id === state.bootstrap.device.active_profile_id) || state.bootstrap.profiles[0] || null;
}

function currentWorkspace() {
  const profile = currentProfile();
  return profile?.workspaces.find((item) => item.id === state.activeWorkspaceId) || profile?.workspaces[0] || null;
}

function presetMap() {
  return new Map((state.bootstrap?.action_presets || []).map((item) => [item.id, item]));
}

function renderAll() {
  if (!state.bootstrap) return;
  renderProfileButton();
  renderWorkspaceTabs();
  renderWorkspace();
  updateStatefulControls();
  if (state.buttonActionRequestId) {
    const metadata = state.actionRequests.get(state.buttonActionRequestId);
    const activeElement = [...document.querySelectorAll(".action-tile")]
      .find((button) => button.dataset.presetId === metadata?.presetId) || null;
    setButtonActionLock(activeElement);
  }
  mobileHaptics.attach(document);
}

function updateStatefulControls() {
  const pcState = state.bootstrap?.state || {};
  if (typeof pcState.recording === "boolean") {
    syncRecordingClock(pcState.recording, pcState.recording_elapsed_ms);
  }
  document.querySelectorAll(".action-tile[data-action-type]").forEach((button) => {
    let active = false;
    let known = false;
    if (button.dataset.actionType === "recording.toggle" && typeof pcState.recording === "boolean") {
      active = pcState.recording; known = true;
    } else if (button.dataset.actionType === "audio.mute_toggle" && typeof pcState.muted === "boolean") {
      active = pcState.muted; known = true;
    }
    button.classList.toggle("active", known && active);
    button.classList.toggle("recording-active", button.dataset.actionType === "recording.toggle" && known && active);
    if (button.hasAttribute("aria-pressed")) button.setAttribute("aria-pressed", String(known && active));
  });
  updateRecordingIndicators();

  const volume = Number(pcState.volume);
  if (Number.isFinite(volume)) {
    document.querySelectorAll('[data-state-key="volume"]').forEach((card) => {
      if (card.dataset.interacting === "true") return;
      card._setStateValue?.(volume);
    });
  }
}

function syncSharedControlValue(stateKey, value, sourceCard) {
  if (!stateKey) return;
  document.querySelectorAll(`[data-state-key="${stateKey}"]`).forEach((card) => {
    if (card !== sourceCard) card._setStateValue?.(value);
  });
}

function renderProfileButton() {
  const profile = currentProfile();
  $("#profileName").textContent = profile?.name || "プロファイルなし";
  $("#profileButton").disabled = !profile || state.bootstrap.profiles.length < 2;
  const list = $("#profileList");
  list.replaceChildren();
  for (const item of state.bootstrap.profiles) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = `selection-item${item.id === profile?.id ? " active" : ""}`;
    button.textContent = item.name;
    button.addEventListener("click", () => selectProfile(item.id));
    list.append(button);
  }
}

function renderWorkspaceTabs() {
  const profile = currentProfile();
  tabsEl.replaceChildren();
  if (!profile || profile.workspaces.length <= 1) {
    tabsEl.hidden = true;
    return;
  }
  tabsEl.hidden = false;
  for (const item of profile.workspaces) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = `workspace-tab${item.id === state.activeWorkspaceId ? " active" : ""}`;
    button.innerHTML = `<span class="tab-glyph" aria-hidden="true">${iconMarkup(item.icon)}</span><span>${escapeHtml(item.name)}</span>`;
    button.addEventListener("click", () => {
      stopAllSensors();
      state.activeWorkspaceId = item.id;
      renderAll();
      workspaceEl.focus({ preventScroll: true });
    });
    tabsEl.append(button);
  }
}

function renderWorkspace() {
  const workspace = currentWorkspace();
  resetKeyboardSession();
  workspaceEl.replaceChildren();
  $("#workspaceTitle").textContent = workspace?.name || "ワークスペースなし";
  if (!workspace) {
    const empty = document.createElement("div");
    empty.className = "component-card size-full";
    empty.innerHTML = "<p>PC側でプロファイルとワークスペースを設定してください。</p>";
    workspaceEl.append(empty);
    return;
  }
  const presets = presetMap();
  let visibleCount = 0;
  for (const component of workspace.components) {
    const element = renderComponent(component, presets);
    if (element) {
      element.classList.add(`size-${component.size || "medium"}`);
      workspaceEl.append(element);
      visibleCount += 1;
    }
  }
  if (!visibleCount) {
    const empty = document.createElement("div");
    empty.className = "component-card size-full";
    empty.innerHTML = "<p>この端末とPCの組み合わせで利用できる部品がありません。</p>";
    workspaceEl.append(empty);
  }
}

function renderComponent(component, presets) {
  switch (component.type) {
    case "button": return renderButton(component, presets.get(component.config.action_preset_id));
    case "touchpad": return renderTouchpad(component);
    case "keyboard": return renderKeyboard(component);
    case "slider": return renderSlider(component, presets.get(component.config.action_preset_id));
    case "dial": return renderDial(component, presets.get(component.config.action_preset_id));
    case "transfer": return renderTransfer(component);
    case "joystick": return renderJoystick(component);
    case "sensor": return renderSensor(component);
    case "feedback": return renderFeedback(component);
    default: return null;
  }
}

function splitGraphemes(value) {
  if (graphemeSegmenter) return [...graphemeSegmenter.segment(value)].map((item) => item.segment);
  return Array.from(value);
}

function keyboardTailEdit(previousValue, nextValue) {
  const previous = splitGraphemes(previousValue);
  const next = splitGraphemes(nextValue);
  let commonPrefix = 0;
  while (
    commonPrefix < previous.length &&
    commonPrefix < next.length &&
    previous[commonPrefix] === next[commonPrefix]
  ) commonPrefix += 1;
  return {
    deleteBefore: previous.length - commonPrefix,
    text: next.slice(commonPrefix).join(""),
    retainedText: previous.slice(0, commonPrefix).join(""),
    removedText: previous.slice(commonPrefix).join(""),
  };
}

function applyKeyboardTailEdit(value, edit) {
  const graphemes = splitGraphemes(value);
  const keep = Math.max(0, graphemes.length - edit.deleteBefore);
  return graphemes.slice(0, keep).join("") + edit.text;
}

function resetKeyboardSession(
  input = state.activeKeyboardInput,
  { blur = false, notify = true } = {},
) {
  const sessionId = state.activeKeyboardSessionId;
  const componentId = state.activeKeyboardComponentId;
  state.activeKeyboardSessionId = null;
  state.activeKeyboardComponentId = null;
  if (notify && sessionId && state.ws?.readyState === WebSocket.OPEN) {
    state.ws.send(JSON.stringify({
      type: "keyboard_deactivate",
      session_id: sessionId,
      component_id: componentId,
    }));
  }
  if (blur && input && document.activeElement === input) input.blur();
  if (input) {
    if (input._syncTimer) clearTimeout(input._syncTimer);
    if (input._flushTimer) clearTimeout(input._flushTimer);
    if (input._ackTimer) clearTimeout(input._ackTimer);
    input._syncTimer = null;
    input._flushTimer = null;
    input._ackTimer = null;
    input.value = "";
    input._sentValue = "";
    input._stateVersion = null;
    input._lastAckedVersion = null;
    input._lastSentVersion = null;
    input._syncing = false;
    input._pendingServerValue = null;
    input._updateKeyboardDisplay?.();
    const status = input.closest(".keyboard-card")?.querySelector("[data-keyboard-state]");
    if (status) status.textContent = "待機中";
  }
  if (!input || state.activeKeyboardInput === input) state.activeKeyboardInput = null;
  state.keyboardViewportBaseline = 0;
  state.keyboardViewportWasReduced = false;
  document.body.classList.remove("keyboard-active");
}

function renderKeyboard(component) {
  const keyboardCapability = state.bootstrap.capabilities.keyboard_input || {};
  const clipboardCapability = state.bootstrap.capabilities.clipboard || {};
  const unavailableReason = !hasPermission("input.keyboard")
    ? "キーボード入力権限がありません。"
    : !hasPermission("clipboard.read")
      ? "PC入力欄の同期にはクリップボード読取権限が必要です。"
      : !hasPermission("clipboard.write")
        ? "PC入力欄の同期にはクリップボード書込権限が必要です。"
        : !keyboardCapability.supported
          ? keyboardCapability.reason || "キーボード入力を利用できません。"
          : !clipboardCapability.supported
            ? clipboardCapability.reason || "PC入力欄を同期できません。"
            : "";
  if (unavailableReason) {
    return state.bootstrap.server.hide_unsupported
      ? null
      : unsupportedCard(component.label, unavailableReason);
  }
  const card = componentCard(component.label || "キーボード");
  card.classList.add("keyboard-card");
  card.innerHTML += `
    <p class="keyboard-instructions">PCの入力欄を選択してからタップしてください。端末の予測変換やスライド入力をそのまま使えます。</p>
    <textarea class="keyboard-input" rows="5" maxlength="20000" inputmode="text" enterkeyhint="enter" autocomplete="on" autocapitalize="sentences" autocorrect="on" spellcheck="true" wrap="soft" aria-label="PCへ入力する文字" placeholder="${escapeHtml(component.config.placeholder || "PCの入力欄を選択してから、ここに入力")}"></textarea>
    <div class="keyboard-footer">
      <span class="keyboard-state" data-keyboard-state>待機中</span>
      <span data-keyboard-count>0文字</span>
      <button class="keyboard-resync" type="button">再同期</button>
      <button class="keyboard-done" type="button">完了</button>
    </div>`;
  const input = card.querySelector(".keyboard-input");
  const status = card.querySelector("[data-keyboard-state]");
  const count = card.querySelector("[data-keyboard-count]");
  const resync = card.querySelector(".keyboard-resync");
  const done = card.querySelector(".keyboard-done");
  input._sentValue = "";
  input._composing = false;
  input._syncing = false;
  input._syncTimer = null;
  input._flushTimer = null;
  input._ackTimer = null;
  input._stateVersion = null;
  input._lastAckedVersion = null;
  input._lastSentVersion = null;
  input._syncProtocol = Number(state.bootstrap?.server?.keyboard_sync_protocol) >= 2 ? 2 : 1;
  input._pendingServerValue = null;
  input._updateKeyboardDisplay = () => {
    count.textContent = `${splitGraphemes(input.value).length}文字`;
    card.classList.toggle("has-text", Boolean(input.value));
  };
  const startAckTimer = () => {
    if (input._ackTimer) clearTimeout(input._ackTimer);
    input._ackTimer = setTimeout(() => {
      if (
        state.activeKeyboardInput !== input
        || input._lastAckedVersion === input._lastSentVersion
      ) return;
      resetKeyboardSession(input, { blur: true });
      toast("PCへの文字反映を確認できなかったため、同期をリセットしました。", true);
    }, KEYBOARD_ACK_TIMEOUT_MS);
  };
  const flushValue = () => {
    if (input._flushTimer) clearTimeout(input._flushTimer);
    input._flushTimer = null;
    if (
      input._composing
      || input._syncing
      || !Number.isInteger(input._stateVersion)
      || state.activeKeyboardInput !== input
      || !state.activeKeyboardSessionId
    ) return;
    const nextValue = input.value;
    const edit = keyboardTailEdit(input._sentValue, nextValue);
    if (!edit.deleteBefore && !edit.text) return;
    const baseVersion = input._stateVersion;
    const nextVersion = baseVersion + 1;
    const sent = send({
      type: "keyboard_edit",
      request_id: uid("keyboard_edit"),
      session_id: state.activeKeyboardSessionId,
      component_id: component.id,
      base_state_version: baseVersion,
      state_version: nextVersion,
      delete_before: edit.deleteBefore,
      text: edit.text,
      retained_text: edit.retainedText,
      removed_text: edit.removedText,
    });
    if (sent) {
      input._sentValue = nextValue;
      input._stateVersion = nextVersion;
      input._lastSentVersion = nextVersion;
      if (input._syncProtocol >= 2) {
        status.textContent = "PCへ反映中…";
        startAckTimer();
      } else {
        status.textContent = "送信済み";
      }
    }
  };
  const syncValue = (event = null, { immediate = false } = {}) => {
    input._updateKeyboardDisplay();
    // Injecting every provisional IME candidate makes the desktop race a
    // sequence of Backspaces. Keep composition realtime on the phone, then
    // send the finalized candidate once composition has ended.
    if (input._composing || event?.isComposing) {
      status.textContent = "変換中";
      return;
    }
    if (input._syncing) {
      status.textContent = "同期中…";
      return;
    }
    status.textContent = "入力中";
    if (input._flushTimer) clearTimeout(input._flushTimer);
    if (immediate) {
      flushValue();
    } else {
      input._flushTimer = setTimeout(flushValue, KEYBOARD_EDIT_BATCH_MS);
    }
  };
  input._syncKeyboardValue = syncValue;
  input._flushKeyboardValue = flushValue;
  const requestSync = () => {
    const sessionId = uid("keyboard_session");
    if (input._syncTimer) clearTimeout(input._syncTimer);
    if (input._flushTimer) clearTimeout(input._flushTimer);
    if (input._ackTimer) clearTimeout(input._ackTimer);
    input._flushTimer = null;
    input._ackTimer = null;
    state.activeKeyboardSessionId = sessionId;
    state.activeKeyboardComponentId = component.id;
    input._syncing = true;
    input._stateVersion = null;
    input._lastAckedVersion = null;
    input._lastSentVersion = null;
    input._syncProtocol = Number(state.bootstrap?.server?.keyboard_sync_protocol) >= 2 ? 2 : 1;
    input._pendingServerValue = null;
    status.textContent = "同期中…";
    const sent = send({
      type: "keyboard_activate",
      request_id: uid("keyboard_sync"),
      session_id: sessionId,
      component_id: component.id,
      keyboard_sync_protocol: 2,
    });
    if (!sent) {
      resetKeyboardSession(input, { blur: true, notify: false });
      return;
    }
    input._syncTimer = setTimeout(() => {
      if (
        state.activeKeyboardSessionId !== sessionId
        || !input._syncing
      ) return;
      resetKeyboardSession(input, { blur: true });
      toast("PC入力欄の同期がタイムアウトしました。入力欄を選び直してください。", true);
    }, KEYBOARD_SYNC_TIMEOUT_MS);
  };
  input.addEventListener("focus", () => {
    if (state.activeKeyboardInput && state.activeKeyboardInput !== input) {
      resetKeyboardSession(state.activeKeyboardInput);
    }
    state.activeKeyboardInput = input;
    state.keyboardViewportBaseline = window.visualViewport?.height || window.innerHeight;
    state.keyboardViewportWasReduced = false;
    document.body.classList.add("keyboard-active");
    requestSync();
    requestAnimationFrame(() => input.scrollIntoView({ block: "nearest" }));
  });
  input.addEventListener("input", syncValue);
  input.addEventListener("compositionstart", () => {
    input._composing = true;
    status.textContent = "変換中";
    input._updateKeyboardDisplay();
  });
  input.addEventListener("compositionend", () => {
    input._composing = false;
    if (input._pendingServerValue !== null) {
      const pending = input._pendingServerValue;
      const localEdit = keyboardTailEdit(input._sentValue, input.value);
      input.value = applyKeyboardTailEdit(pending.text, localEdit);
      input._sentValue = pending.text;
      input._stateVersion = pending.stateVersion;
      input._lastAckedVersion = pending.stateVersion;
      input._lastSentVersion = pending.stateVersion;
      input._pendingServerValue = null;
      input._syncing = false;
      input.setSelectionRange(input.value.length, input.value.length);
    }
    syncValue(null, { immediate: true });
  });
  input.addEventListener("blur", () => {
    input._flushKeyboardValue?.();
    status.textContent = "待機中";
    resetKeyboardSession(input);
  });
  resync.addEventListener("pointerdown", (event) => event.preventDefault());
  resync.addEventListener("click", () => {
    input.value = "";
    input._sentValue = "";
    input._updateKeyboardDisplay();
    requestSync();
  });
  done.addEventListener("click", () => input.blur());
  input._updateKeyboardDisplay();
  return card;
}

function hasPermission(permission) {
  return state.bootstrap?.device.permissions.includes(permission);
}

function actionAvailable(preset) {
  if (!preset || !preset.enabled) return false;
  if (preset.required_permission && !hasPermission(preset.required_permission)) return false;
  return Boolean(preset.support?.supported);
}

function renderButton(component, preset) {
  if (!actionAvailable(preset)) {
    if (state.bootstrap.server.hide_unsupported) return null;
    return unsupportedCard(component.label, preset?.support?.reason || "この操作は利用できません。");
  }
  const button = document.createElement("button");
  button.type = "button";
  button.className = "action-tile";
  button.dataset.actionType = preset.action_type;
  button.dataset.presetId = preset.id;
  button.dataset.defaultLabel = component.label || preset.name;
  button.style.setProperty("--hold-duration", `${component.config.hold_ms || 800}ms`);
  button.innerHTML = `<span class="tile-icon" aria-hidden="true">${iconMarkup(component.icon)}</span><span class="tile-label">${escapeHtml(component.label || preset.name)}</span><span class="tile-recording-status" aria-hidden="true"></span><span class="tile-result" aria-hidden="true"></span><span class="hold-progress"></span>`;
  const interaction = component.config.interaction || "tap";
  const invoke = () => {
    if (state.buttonActionRequestId || button.classList.contains("pending")) return;
    const stateKey = preset.action_type === "recording.toggle"
      ? "recording"
      : preset.action_type.startsWith("audio.") ? "volume" : null;
    sendAction(preset.id, null, null, { stateKey, settleElement: button, buttonAction: true });
  };
  if (interaction === "toggle") button.setAttribute("aria-pressed", "false");
  if (interaction === "long_press") attachLongPress(button, invoke);
  else attachIntentionalTap(button, invoke);
  return button;
}

function attachIntentionalTap(button, callback) {
  const rejectAfterMs = 600;
  const maxTravelPx = 10;
  let contact = null;
  let suppressClickUntil = 0;

  const finish = (event, cancelled = false) => {
    if (!contact || event.pointerId !== contact.pointerId) return;
    clearTimeout(contact.timer);
    const heldTooLong = contact.rejected || performance.now() - contact.startedAt >= rejectAfterMs;
    const rejected = cancelled || contact.moved || heldTooLong;
    if (rejected) {
      suppressClickUntil = performance.now() + 800;
      button.dataset.suppressNextClick = "true";
      setTimeout(() => delete button.dataset.suppressNextClick, 820);
    }
    contact = null;
  };

  button.addEventListener("pointerdown", (event) => {
    if (event.pointerType !== "touch" && event.pointerType !== "pen") return;
    const nextContact = {
      pointerId: event.pointerId,
      startedAt: performance.now(),
      startX: event.clientX,
      startY: event.clientY,
      moved: false,
      rejected: false,
      timer: null,
    };
    nextContact.timer = setTimeout(() => {
      if (contact !== nextContact) return;
      nextContact.rejected = true;
      mobileHaptics.trigger("selection");
      button.classList.add("tap-rejected");
      setTimeout(() => button.classList.remove("tap-rejected"), 320);
    }, rejectAfterMs);
    contact = nextContact;
  });
  button.addEventListener("pointermove", (event) => {
    if (!contact || event.pointerId !== contact.pointerId) return;
    if (Math.hypot(event.clientX - contact.startX, event.clientY - contact.startY) > maxTravelPx) {
      contact.moved = true;
    }
  });
  button.addEventListener("pointerup", (event) => finish(event));
  button.addEventListener("pointercancel", (event) => finish(event, true));
  button.addEventListener("contextmenu", (event) => event.preventDefault());
  button.addEventListener("click", (event) => {
    if (performance.now() < suppressClickUntil) {
      event.preventDefault();
      event.stopPropagation();
      delete button.dataset.suppressNextClick;
      return;
    }
    callback();
  });
}

function attachLongPress(button, callback) {
  let timer = null;
  let completed = false;
  const start = (event) => {
    event.preventDefault();
    completed = false;
    button.classList.add("holding");
    timer = setTimeout(() => {
      completed = true;
      mobileHaptics.trigger("success");
      callback();
      button.classList.remove("holding");
    }, Number.parseInt(getComputedStyle(button).getPropertyValue("--hold-duration")) || 800);
  };
  const cancel = () => {
    clearTimeout(timer);
    timer = null;
    button.classList.remove("holding");
    if (!completed) mobileHaptics.trigger("selection");
  };
  button.addEventListener("pointerdown", start);
  button.addEventListener("pointerup", cancel);
  button.addEventListener("pointercancel", cancel);
  button.addEventListener("pointerleave", cancel);
}

function renderTouchpad(component) {
  if (!hasPermission("input.pointer") || !state.bootstrap.capabilities.pointer_input?.supported) {
    return state.bootstrap.server.hide_unsupported ? null : unsupportedCard(component.label, state.bootstrap.capabilities.pointer_input?.reason || "ポインター入力を利用できません。");
  }
  const card = document.createElement("section");
  card.className = "component-card touchpad";
  card.setAttribute("aria-label", component.label || "トラックパッド");
  let rotation = normalizeTrackpadRotation(component.config.rotation_degrees);
  let visualRotation = -rotation;
  card.innerHTML = `
    <div class="trackpad-toolbar">
      <output data-trackpad-rotation>向き ${rotation}°</output>
      <button type="button" data-trackpad-rotate aria-label="操作方向を90度回転">90°回転</button>
      <button type="button" data-trackpad-maximize aria-pressed="false">最大化</button>
    </div>
    <div class="touchpad-brand" aria-hidden="true">
      <img src="/static/praxis-trackpad-mark.png?v=2" alt="" draggable="false">
    </div>`;
  const rotationOutput = card.querySelector("[data-trackpad-rotation]");
  const rotateButton = card.querySelector("[data-trackpad-rotate]");
  const maximizeButton = card.querySelector("[data-trackpad-maximize]");
  const brand = card.querySelector(".touchpad-brand");
  brand.style.setProperty("--trackpad-brand-rotation", `${visualRotation}deg`);
  rotateButton.addEventListener("click", () => {
    rotation = (rotation + 90) % 360;
    visualRotation -= 90;
    rotationOutput.textContent = `向き ${rotation}°`;
    brand.style.setProperty("--trackpad-brand-rotation", `${visualRotation}deg`);
  });
  maximizeButton.addEventListener("click", () => {
    const maximized = card.classList.toggle("maximized");
    maximizeButton.textContent = maximized ? "元に戻す" : "最大化";
    maximizeButton.setAttribute("aria-pressed", String(maximized));
  });
  attachTouchpad(card, component.config, () => rotation);
  return card;
}

function normalizeTrackpadRotation(value) {
  const rotation = Number(value);
  return [0, 90, 180, 270].includes(rotation) ? rotation : 0;
}

function rotateTrackpadDelta(dx, dy, rotation) {
  if (rotation === 90) return { x: -dy, y: dx };
  if (rotation === 180) return { x: -dx, y: -dy };
  if (rotation === 270) return { x: dy, y: -dx };
  return { x: dx, y: dy };
}

function attachTouchpad(element, config, getRotation = () => 0) {
  // A native switch overlay enables iPhone haptics, but WebKit throttles drag events on form
  // controls. The trackpad uses the plain surface so pointer motion stays responsive.
  const interactionTarget = element;
  const pointers = new Map();
  let gestureStart = 0;
  let gestureMaxPointers = 0;
  let gestureCancelled = false;
  let moved = 0;
  let dragTimer = null;
  let dragging = false;
  let lastCenter = null;
  let moveFrame = null;
  let moveTimer = null;
  let pendingMoveX = 0;
  let pendingMoveY = 0;
  let interpolationSlices = 0;
  let inertiaFrame = null;
  let inertiaLastOutputAt = 0;
  let inertiaPredictedX = 0;
  let inertiaPredictedY = 0;
  let pointerVelocityX = 0;
  let pointerVelocityY = 0;
  let inertiaStepCount = 0;
  let inertiaMaxAge = 0;
  let motionEventCount = 0;
  let motionSendCount = 0;
  let motionLastEventAt = 0;
  let motionMaxGap = 0;
  const interpolationMs = Math.max(0, Math.min(Number(config.interpolation_ms ?? 8) || 0, 32));
  const interpolationSliceMs = Math.max(4, interpolationMs / 2);
  const inertiaDelayMs = Math.max(4, Math.min(Number(config.inertia_delay_ms ?? 24) || 24, 64));
  const inertiaDurationMs = Math.max(0, Math.min(Number(config.inertia_ms ?? 96) || 0, 200));

  const sendPointerPacket = (dx, dy) => {
    motionSendCount += 1;
    return send({
      type: "pointer_move",
      dx,
      dy,
      sensitivity: config.sensitivity || 1,
      acceleration: config.acceleration ?? 0.15,
    });
  };

  const clearMoveSchedule = () => {
    if (moveFrame !== null) cancelAnimationFrame(moveFrame);
    moveFrame = null;
    if (moveTimer !== null) clearTimeout(moveTimer);
    moveTimer = null;
  };
  const schedulePointerFlush = () => {
    if (moveFrame !== null || moveTimer !== null) return;
    moveTimer = setTimeout(() => {
      moveTimer = null;
      flushPointerMove();
    }, interpolationSliceMs);
  };
  const flushPointerMove = (force = false) => {
    clearMoveSchedule();
    if (!pendingMoveX && !pendingMoveY) {
      interpolationSlices = 0;
      return;
    }
    if (!force && state.ws?.readyState === WebSocket.OPEN && state.ws.bufferedAmount > 2048) {
      moveFrame = requestAnimationFrame(() => flushPointerMove());
      return;
    }

    const slices = force ? 1 : Math.max(1, interpolationSlices);
    const sendX = pendingMoveX / slices;
    const sendY = pendingMoveY / slices;
    pendingMoveX -= sendX;
    pendingMoveY -= sendY;
    interpolationSlices = force ? 0 : slices - 1;
    if (Math.abs(pendingMoveX) < 0.001) pendingMoveX = 0;
    if (Math.abs(pendingMoveY) < 0.001) pendingMoveY = 0;
    sendPointerPacket(sendX, sendY);
    if (pendingMoveX || pendingMoveY) schedulePointerFlush();
  };
  const queuePointerMove = (dx, dy) => {
    if (!dx && !dy) return;
    if (
      state.ws?.readyState === WebSocket.OPEN &&
      state.ws.bufferedAmount < 512
    ) {
      const magnitude = Math.hypot(dx, dy);
      if (interpolationMs <= 0 || magnitude < 1.25) {
        sendPointerPacket(dx, dy);
        return;
      }

      // Preserve a responsive leading edge, then distribute the remainder over
      // two short timer slices. This smooths sparse Safari pointer events without
      // introducing the long tail of a conventional moving-average filter.
      const immediateRatio = magnitude >= 8 ? 0.5 : 0.6;
      sendPointerPacket(dx * immediateRatio, dy * immediateRatio);
      pendingMoveX += dx * (1 - immediateRatio);
      pendingMoveY += dy * (1 - immediateRatio);
      interpolationSlices = Math.max(interpolationSlices, 2);
      schedulePointerFlush();
      return;
    }
    pendingMoveX += dx;
    pendingMoveY += dy;
    interpolationSlices = 1;
    if (moveFrame === null && moveTimer === null) {
      moveFrame = requestAnimationFrame(() => flushPointerMove());
    }
  };

  const cancelInertiaFrame = () => {
    if (inertiaFrame !== null) cancelAnimationFrame(inertiaFrame);
    inertiaFrame = null;
    inertiaLastOutputAt = 0;
  };
  const resetInertia = () => {
    cancelInertiaFrame();
    inertiaPredictedX = 0;
    inertiaPredictedY = 0;
    pointerVelocityX = 0;
    pointerVelocityY = 0;
  };
  const updatePointerVelocity = (dx, dy, elapsedMs) => {
    if (!(elapsedMs > 0)) return;
    const sampleX = dx / elapsedMs;
    const sampleY = dy / elapsedMs;
    const blend = elapsedMs > 50 ? 0.75 : 0.55;
    pointerVelocityX += (sampleX - pointerVelocityX) * blend;
    pointerVelocityY += (sampleY - pointerVelocityY) * blend;
    const speed = Math.hypot(pointerVelocityX, pointerVelocityY);
    if (speed > 2.5) {
      pointerVelocityX *= 2.5 / speed;
      pointerVelocityY *= 2.5 / speed;
    }
  };
  const runInertia = (now) => {
    inertiaFrame = null;
    if (
      inertiaDurationMs <= 0 ||
      pointers.size !== 1 ||
      gestureMaxPointers !== 1 ||
      !motionLastEventAt
    ) return;

    const gapMs = now - motionLastEventAt;
    const inertiaAge = gapMs - inertiaDelayMs;
    if (inertiaAge > 0 && inertiaAge <= inertiaDurationMs) {
      const intervalStart = motionLastEventAt + inertiaDelayMs;
      const elapsedMs = Math.min(32, Math.max(0, now - (inertiaLastOutputAt || intervalStart)));
      const progress = Math.min(1, inertiaAge / inertiaDurationMs);
      const decay = progress < 0.5 ? 1 : (1 - progress) * 2;
      const dx = pointerVelocityX * elapsedMs * decay;
      const dy = pointerVelocityY * elapsedMs * decay;
      if (Math.hypot(dx, dy) >= 0.05) {
        inertiaPredictedX += dx;
        inertiaPredictedY += dy;
        inertiaStepCount += 1;
        inertiaMaxAge = Math.max(inertiaMaxAge, inertiaAge);
        queuePointerMove(dx, dy);
      }
      inertiaLastOutputAt = now;
    }
    if (gapMs < inertiaDelayMs + inertiaDurationMs) {
      inertiaFrame = requestAnimationFrame(runInertia);
    }
  };
  const startInertiaWatch = () => {
    if (inertiaDurationMs <= 0 || inertiaFrame !== null) return;
    inertiaFrame = requestAnimationFrame(runInertia);
  };
  const reconcileInertia = (dx, dy) => {
    cancelInertiaFrame();
    if (!inertiaPredictedX && !inertiaPredictedY) return { x: dx, y: dy };
    // Scheduled interpolation pieces belong to the prediction too. Commit them
    // before reconciling so the real touch coordinate remains the source of truth.
    flushPointerMove(true);
    const corrected = {
      x: dx - inertiaPredictedX,
      y: dy - inertiaPredictedY,
    };
    inertiaPredictedX = 0;
    inertiaPredictedY = 0;
    return corrected;
  };

  const center = () => {
    const values = [...pointers.values()];
    if (!values.length) return null;
    return {
      x: values.reduce((sum, item) => sum + item.x, 0) / values.length,
      y: values.reduce((sum, item) => sum + item.y, 0) / values.length,
    };
  };
  const releaseDrag = () => {
    clearTimeout(dragTimer);
    dragTimer = null;
    if (dragging) send({ type: "pointer_up", button: "left" });
    dragging = false;
    element.classList.remove("dragging");
  };

  interactionTarget.addEventListener("pointerdown", (event) => {
    if (pointers.size >= 2) return;
    resetInertia();
    flushPointerMove(true);
    const newGesture = pointers.size === 0;
    interactionTarget.setPointerCapture(event.pointerId);
    pointers.set(event.pointerId, { x: event.clientX, y: event.clientY, startX: event.clientX, startY: event.clientY });
    if (newGesture) {
      gestureStart = performance.now();
      gestureMaxPointers = 1;
      gestureCancelled = false;
      moved = 0;
      motionEventCount = 0;
      motionSendCount = 0;
      motionLastEventAt = 0;
      motionMaxGap = 0;
      inertiaStepCount = 0;
      inertiaMaxAge = 0;
    } else {
      gestureMaxPointers = 2;
    }
    lastCenter = center();
    if (gestureMaxPointers === 1) {
      dragTimer = setTimeout(() => {
        if (moved < 8 && pointers.size === 1 && gestureMaxPointers === 1) {
          dragging = true;
          element.classList.add("dragging");
          send({ type: "pointer_down", button: "left" });
          mobileHaptics.trigger("light");
        }
      }, config.hold_to_drag_ms || 320);
    } else {
      releaseDrag();
    }
  });

  const updatePointerMotion = (event) => {
    const item = pointers.get(event.pointerId);
    if (!item) return;
    const eventAt = performance.now();
    const eventGap = motionLastEventAt ? eventAt - motionLastEventAt : 0;
    if (motionLastEventAt) motionMaxGap = Math.max(motionMaxGap, eventGap);
    motionLastEventAt = eventAt;
    motionEventCount += 1;
    item.x = event.clientX;
    item.y = event.clientY;
    moved = Math.max(moved, Math.hypot(item.x - item.startX, item.y - item.startY));
    const nextCenter = center();
    if (!lastCenter || !nextCenter) return;
    const dx = nextCenter.x - lastCenter.x;
    const dy = nextCenter.y - lastCenter.y;
    lastCenter = nextCenter;
    const delta = rotateTrackpadDelta(dx, dy, getRotation());
    if (gestureMaxPointers === 1 && pointers.size === 1) {
      const correctedDelta = reconcileInertia(delta.x, delta.y);
      updatePointerVelocity(delta.x, delta.y, eventGap);
      queuePointerMove(correctedDelta.x, correctedDelta.y);
      startInertiaWatch();
    } else if (gestureMaxPointers === 2 && pointers.size === 2) {
      resetInertia();
      send({ type: "scroll", dx: delta.x / 12, dy: -delta.y / 12 * (config.scroll_sensitivity || 1) });
    }
  };
  const pointerMotionEvent = "onpointerrawupdate" in globalThis ? "pointerrawupdate" : "pointermove";
  interactionTarget.addEventListener(pointerMotionEvent, updatePointerMotion);

  const end = (event, canClick) => {
    if (!pointers.has(event.pointerId)) return;
    resetInertia();
    flushPointerMove(true);
    pointers.delete(event.pointerId);
    clearTimeout(dragTimer);
    dragTimer = null;
    if (!canClick) gestureCancelled = true;
    const wasDragging = dragging;
    if (wasDragging) releaseDrag();

    if (pointers.size) {
      lastCenter = center();
      return;
    }

    const elapsed = performance.now() - gestureStart;
    if (!wasDragging && !gestureCancelled && elapsed < 280 && moved < 8) {
      if (gestureMaxPointers === 1 && config.tap_to_click !== false) send({ type: "pointer_click", button: "left" });
      if (gestureMaxPointers === 2 && config.two_finger_tap_right_click !== false) send({ type: "pointer_click", button: "right" });
    }
    if (elapsed >= 100 && motionEventCount) {
      globalThis.PraxisBoot?.mark("trackpad_stats", {
        duration_ms: Math.round(elapsed),
        events: motionEventCount,
        sends: motionSendCount,
        max_gap_ms: Math.round(motionMaxGap),
        interpolation_ms: interpolationMs,
        inertia_steps: inertiaStepCount,
        max_inertia_ms: Math.round(inertiaMaxAge),
      });
    }
    gestureMaxPointers = 0;
    gestureCancelled = false;
    lastCenter = null;
    releaseDrag();
  };
  interactionTarget.addEventListener("pointerup", (event) => end(event, true));
  interactionTarget.addEventListener("pointercancel", (event) => end(event, false));
  interactionTarget.addEventListener("lostpointercapture", (event) => end(event, false));
}

function renderSlider(component, preset) {
  if (!actionAvailable(preset)) return state.bootstrap.server.hide_unsupported ? null : unsupportedCard(component.label, preset?.support?.reason || "利用できません。");
  const card = componentCard(component.label || preset.name);
  const min = Number(component.config.min ?? 0);
  const max = Number(component.config.max ?? 100);
  const step = Number(component.config.step ?? 1);
  const value = Number(component.config.value ?? min);
  card.insertAdjacentHTML("beforeend", `<div class="range-row"><input class="range-control" type="range" min="${min}" max="${max}" step="${step}" value="${value}" aria-label="${escapeHtml(component.label)}"><output class="value-pill">${value}</output></div>`);
  const input = card.querySelector("input");
  const output = card.querySelector("output");
  const rangeRow = card.querySelector(".range-row");
  const hapticRate = createHapticRateLimiter(component.config.haptic_frequency_hz ?? 8);
  const hapticStep = Math.max(
    Number(component.config.haptic_step ?? step),
    Number.EPSILON,
  );
  let lastHapticValue = value;
  const pulseForValue = (next, force = false) => {
    if (!force && Math.abs(next - lastHapticValue) < hapticStep) return;
    if (hapticRate.trigger("selection", force)) lastHapticValue = next;
  };
  const stateKey = preset.action_type === "audio.volume_set" ? "volume" : null;
  if (stateKey) card.dataset.stateKey = stateKey;
  const setDisplayedValue = (next) => {
    const normalized = Math.max(min, Math.min(max, min + Math.round((Number(next) - min) / step) * step));
    input.value = String(normalized);
    output.textContent = input.value;
  };
  card._setStateValue = setDisplayedValue;
  const sendValue = throttle((next) => {
    sendAction(preset.id, Number(next), null, { stateKey });
  }, 80);
  const applyValue = (next) => {
    setDisplayedValue(next);
    card.dataset.interacting = "true";
    syncSharedControlValue(stateKey, Number(input.value), card);
    pulseForValue(Number(input.value));
    // Commit volume only at the end of a deliberate gesture. Other generic
    // sliders retain their live-update behavior.
    if (!stateKey) sendValue(input.value);
  };
  const settleValue = () => {
    sendValue.cancel();
    sendAction(preset.id, Number(input.value), null, { stateKey, settleElement: card });
    pulseForValue(Number(input.value), true);
  };
  const hapticSurface = mobileHaptics.attachSurface(
    rangeRow,
    { touchAction: "pan-y", borderRadius: "999px" },
  );
  if (hapticSurface) {
    input.classList.add("haptic-underlay");
    let activePointer = null;
    let startX = 0;
    let startY = 0;
    let adjusting = false;
    const valueAt = (clientX) => {
      const bounds = input.getBoundingClientRect();
      const ratio = Math.max(0, Math.min(1, (clientX - bounds.left) / (bounds.width || 1)));
      const raw = min + ratio * (max - min);
      return Math.max(min, Math.min(max, min + Math.round((raw - min) / step) * step));
    };
    const updateFromPointer = (event) => applyValue(valueAt(event.clientX));
    hapticSurface.addEventListener("pointerdown", (event) => {
      if (activePointer !== null) return;
      activePointer = event.pointerId;
      startX = event.clientX;
      startY = event.clientY;
      adjusting = false;
      hapticSurface.setPointerCapture(event.pointerId);
    });
    hapticSurface.addEventListener("pointermove", (event) => {
      if (event.pointerId !== activePointer) return;
      if (!adjusting) {
        const dx = event.clientX - startX;
        const dy = event.clientY - startY;
        if (Math.hypot(dx, dy) < 8) return;
        if (Math.abs(dx) <= Math.abs(dy)) return;
        adjusting = true;
      }
      updateFromPointer(event);
    });
    const finish = (event, commit) => {
      if (event.pointerId !== activePointer) return;
      if (commit && adjusting) {
        updateFromPointer(event);
        settleValue();
      } else {
        sendValue.cancel();
        delete card.dataset.interacting;
        updateStatefulControls();
      }
      activePointer = null;
      adjusting = false;
    };
    hapticSurface.addEventListener("pointerup", (event) => finish(event, true));
    hapticSurface.addEventListener("pointercancel", (event) => finish(event, false));
    hapticSurface.addEventListener("lostpointercapture", (event) => finish(event, false));
  } else {
    input.addEventListener("input", () => applyValue(input.value));
    input.addEventListener("change", settleValue);
  }
  return card;
}

function renderDial(component, preset) {
  if (!actionAvailable(preset)) return state.bootstrap.server.hide_unsupported ? null : unsupportedCard(component.label, preset?.support?.reason || "利用できません。");
  const card = componentCard(component.label || preset.name);
  const min = Number(component.config.min ?? 0);
  const max = Number(component.config.max ?? 100);
  const step = Number(component.config.step ?? 1);
  let value = Number(component.config.value ?? min);
  card.insertAdjacentHTML("beforeend", `<div class="dial-wrap"><div class="dial" role="slider" tabindex="0" aria-valuemin="${min}" aria-valuemax="${max}" aria-valuenow="${value}"><svg viewBox="0 0 180 180" aria-hidden="true"><circle class="dial-track" cx="90" cy="90" r="72"></circle><circle class="dial-value" cx="90" cy="90" r="72"></circle></svg><div class="dial-center"><div><strong>${value}</strong><small>上下にドラッグ</small></div></div></div></div>`);
  const dial = card.querySelector(".dial");
  const circle = card.querySelector(".dial-value");
  const valueEl = card.querySelector("strong");
  const circumference = 2 * Math.PI * 72;
  circle.style.strokeDasharray = String(circumference);
  const hapticSurface =
    mobileHaptics.attachSurface(dial, { touchAction: "none", borderRadius: "50%" });
  const interactionTarget = hapticSurface || dial;
  const hapticRate = createHapticRateLimiter(component.config.haptic_frequency_hz ?? 8);
  const hapticStep = Math.max(
    Number(component.config.haptic_step ?? step),
    Number.EPSILON,
  );
  let lastHapticValue = value;
  let startY = 0;
  let startValue = value;
  let activePointer = null;
  let adjusting = false;
  const stateKey = preset.action_type === "audio.volume_set" ? "volume" : null;
  const update = (next, emit = true) => {
    value = Math.max(min, Math.min(max, Math.round(next / step) * step));
    const ratio = (value - min) / (max - min || 1);
    circle.style.strokeDashoffset = String(circumference * (1 - ratio));
    valueEl.textContent = String(value);
    dial.setAttribute("aria-valuenow", String(value));
    if (stateKey && emit) syncSharedControlValue(stateKey, value, card);
    if (emit) {
      if (Math.abs(value - lastHapticValue) >= hapticStep && hapticRate.trigger("selection")) {
        lastHapticValue = value;
      }
      if (!stateKey) sendDial(value);
    }
  };
  const sendDial = throttle((next) => sendAction(preset.id, next, null, { stateKey }), 80);
  card._setStateValue = (next) => update(Number(next), false);
  if (stateKey) card.dataset.stateKey = stateKey;
  update(value, false);
  interactionTarget.addEventListener("pointerdown", (event) => {
    if (activePointer !== null) return;
    if (!hapticSurface) event.preventDefault();
    activePointer = event.pointerId;
    adjusting = false;
    interactionTarget.setPointerCapture(event.pointerId);
    startY = event.clientY;
    startValue = value;
  });
  interactionTarget.addEventListener("pointermove", (event) => {
    if (event.pointerId !== activePointer || !interactionTarget.hasPointerCapture(event.pointerId)) return;
    if (!hapticSurface) event.preventDefault();
    if (!adjusting) {
      if (Math.abs(event.clientY - startY) < 8) return;
      adjusting = true;
      card.dataset.interacting = "true";
      mobileHaptics.trigger("selection");
    }
    const span = max - min;
    update(startValue + (startY - event.clientY) / 180 * span);
  });
  const finish = (event, commit) => {
    if (event.pointerId !== activePointer) return;
    sendDial.cancel();
    if (commit && adjusting) {
      sendAction(preset.id, value, null, { stateKey, settleElement: card });
      hapticRate.trigger("selection", true);
    } else {
      if (stateKey) {
        update(startValue, false);
        syncSharedControlValue(stateKey, startValue, card);
      }
      delete card.dataset.interacting;
      updateStatefulControls();
    }
    activePointer = null;
    adjusting = false;
  };
  interactionTarget.addEventListener("pointerup", (event) => finish(event, true));
  interactionTarget.addEventListener("pointercancel", (event) => finish(event, false));
  interactionTarget.addEventListener("lostpointercapture", (event) => finish(event, false));
  dial.addEventListener("keydown", (event) => {
    if (event.key === "ArrowUp" || event.key === "ArrowRight") {
      event.preventDefault(); update(value + step);
      sendAction(preset.id, value, null, { stateKey });
    }
    if (event.key === "ArrowDown" || event.key === "ArrowLeft") {
      event.preventDefault(); update(value - step);
      sendAction(preset.id, value, null, { stateKey });
    }
  });
  return card;
}

function renderTransfer(component) {
  const clipboardCapability = state.bootstrap.capabilities?.clipboard || {};
  const canRead = hasPermission("clipboard.read") && clipboardCapability.supported;
  const canWrite = hasPermission("clipboard.write") && clipboardCapability.supported;
  const canUpload = hasPermission("file.upload");
  const canDownload = hasPermission("file.download");
  if (!canRead && !canWrite && !canUpload && !canDownload) return state.bootstrap.server.hide_unsupported ? null : unsupportedCard(component.label, "受け渡し権限がありません。");
  const card = componentCard(component.label || "クリップボード／ファイル");
  card.insertAdjacentHTML("beforeend", `
    <textarea class="transfer-text" placeholder="ここへ貼り付けるか、PCから取得します" aria-label="クリップボード内容"></textarea>
    ${clipboardCapability.supported ? "" : `<p class="fine-print transfer-warning">${escapeHtml(clipboardCapability.reason || "PCのクリップボードを利用できません。")}</p>`}
    <div class="transfer-actions">
      ${canWrite ? '<button type="button" data-send-clipboard>PCへ送る</button>' : ''}
      ${canRead ? '<button type="button" data-read-clipboard>PCから取得</button>' : ''}
      <button type="button" data-copy-local>端末でコピー</button>
      ${canUpload ? '<label class="file-picker-label">ファイルを送る<input type="file" multiple></label>' : ''}
      ${canDownload ? '<button type="button" data-refresh-files>PCのファイル</button>' : ''}
    </div>
    <p class="fine-print transfer-status" role="status"></p>
    <p class="fine-print transfer-location">PC保存先: <code>${escapeHtml(state.bootstrap.server.transfer_directory || "受け渡しフォルダ")}</code></p>
    <div class="file-list"></div>
  `);
  const textarea = card.querySelector("textarea");
  card.querySelector("[data-send-clipboard]")?.addEventListener("click", () => send({ type: "clipboard_set", request_id: uid(), text: textarea.value }));
  card.querySelector("[data-read-clipboard]")?.addEventListener("click", () => send({ type: "clipboard_get", request_id: uid() }));
  card.querySelector("[data-copy-local]")?.addEventListener("click", async () => {
    try {
      if (navigator.clipboard && window.isSecureContext) await navigator.clipboard.writeText(textarea.value);
      else {
        textarea.focus();
        textarea.select();
        document.execCommand("copy");
      }
      toast("端末のクリップボードへコピーしました。", false);
    } catch { toast("コピーできません。テキストを選択して手動でコピーしてください。", true); }
  });
  card.querySelector("input[type=file]")?.addEventListener("change", async (event) => {
    const status = card.querySelector(".transfer-status");
    const picker = card.querySelector(".file-picker-label");
    const files = [...event.target.files];
    const maxBytes = Number(state.bootstrap.server.max_upload_mb || 100) * 1024 * 1024;
    picker?.classList.add("busy");
    for (const file of files) {
      if (file.size > maxBytes) {
        const message = `${file.name}は送信上限（${state.bootstrap.server.max_upload_mb} MB）を超えています。`;
        status.textContent = message;
        addFeedback(message, "error");
        continue;
      }
      status.textContent = `${file.name}をPCへ送信中…`;
      try {
        const result = await uploadFile(file);
        status.textContent = `送信完了: ${result.name}（${formatBytes(result.size)}）／保存先フォルダ: ${result.saved_to}`;
        addFeedback(`送信完了: ${result.name}`, "ok");
        toast(`${result.name}をPCへ送りました。`);
      } catch (error) {
        status.textContent = `送信失敗: ${error.message}`;
        addFeedback(`送信失敗: ${error.message}`, "error");
        toast(error.message, true);
      }
    }
    picker?.classList.remove("busy");
    event.target.value = "";
    if (canDownload && files.length) refreshFileList(card);
  });
  card.querySelector("[data-refresh-files]")?.addEventListener("click", (event) => refreshFileList(card, event.currentTarget));
  card._setClipboardText = (text) => { textarea.value = text; textarea.focus(); };
  return card;
}

async function uploadFile(file) {
  const form = new FormData();
  form.append("file", file, file.name);
  return api("/api/mobile/upload", { method: "POST", body: form });
}

function setTransferButtonBusy(button, busy, label = "取得") {
  if (!button) return;
  if (!button.dataset.defaultLabel) button.dataset.defaultLabel = button.textContent.trim();
  button.disabled = busy;
  button.classList.toggle("busy", busy);
  button.setAttribute("aria-busy", String(busy));
  button.textContent = busy ? label : button.dataset.defaultLabel;
}

async function refreshFileList(card, triggerButton = null) {
  const list = card.querySelector(".file-list");
  setTransferButtonBusy(triggerButton, true, "一覧を取得中…");
  list.innerHTML = "<p class='fine-print'>読み込み中…</p>";
  try {
    const payload = await api("/api/mobile/files");
    list.replaceChildren();
    if (!payload.files.length) {
      list.innerHTML = "<p class='fine-print'>受け渡しフォルダにファイルはありません。</p>";
      return;
    }
    for (const file of payload.files) {
      const row = document.createElement("div");
      row.className = "file-row";
      row.innerHTML = `<span>${escapeHtml(file.name)} · ${formatBytes(file.size)}</span><button type="button">取得</button>`;
      row.querySelector("button").addEventListener("click", (event) => downloadFile(file.name, event.currentTarget, card));
      list.append(row);
    }
  } catch (error) {
    list.innerHTML = `<p class="fine-print">${escapeHtml(error.message)}</p>`;
  } finally {
    setTransferButtonBusy(triggerButton, false);
  }
}

async function downloadFile(filename, button, card) {
  const status = card.querySelector(".transfer-status");
  setTransferButtonBusy(button, true, "取得中…");
  status.textContent = `${filename}をPCから取得中…`;
  try {
    const response = await api(`/api/mobile/files/${encodeURIComponent(filename)}`);
    const blob = await response.blob();
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = filename;
    anchor.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    button.classList.add("complete");
    button.textContent = "取得完了 ✓";
    status.textContent = `取得完了: ${filename}`;
    addFeedback(`取得完了: ${filename}`, "ok");
    mobileHaptics.trigger("success");
  } catch (error) {
    button.classList.add("failed");
    button.textContent = "取得失敗 ×";
    status.textContent = `取得失敗: ${error.message}`;
    toast(error.message, true);
  } finally {
    setTimeout(() => {
      button.classList.remove("busy", "complete", "failed");
      setTransferButtonBusy(button, false);
    }, 900);
  }
}

function renderJoystick(component) {
  const pointerOutput = (component.config.output || "pointer") === "pointer";
  const pointerAvailable =
    hasPermission("input.pointer") && state.bootstrap.capabilities.pointer_input?.supported;
  if (!hasPermission("joystick.stream")) {
    return state.bootstrap.server.hide_unsupported ? null : unsupportedCard(component.label, "ジョイスティック送信権限がありません。");
  }
  if (pointerOutput && !pointerAvailable) {
    return state.bootstrap.server.hide_unsupported ? null : unsupportedCard(
      component.label,
      state.bootstrap.capabilities.pointer_input?.reason || "ポインター入力を利用できません。",
    );
  }
  const card = componentCard(component.label || "ジョイスティック");
  const description = pointerOutput
    ? "傾けた方向と強さでPCのマウスポインターを動かします。"
    : "値をPCへ送信します。必要に応じて登録済みスクリプトを割り当てます。";
  card.insertAdjacentHTML("beforeend", `<div class="joystick-area" aria-label="2軸ジョイスティック"><div class="joystick-knob"></div></div><p class="fine-print">${description}</p>`);
  const area = card.querySelector(".joystick-area");
  const knob = card.querySelector(".joystick-knob");
  const sendJoy = throttle((x, y) => send({ type: "joystick", component_id: component.id, payload: { x, y } }), 1000 / Math.min(30, component.config.rate_hz || 30));
  const update = (event) => {
    const rect = area.getBoundingClientRect();
    const radius = rect.width / 2;
    let x = (event.clientX - rect.left - radius) / radius;
    let y = -(event.clientY - rect.top - radius) / radius;
    const length = Math.hypot(x, y);
    if (length > 1) { x /= length; y /= length; }
    const deadzone = component.config.deadzone ?? .08;
    if (Math.hypot(x, y) < deadzone) { x = 0; y = 0; }
    knob.style.transform = `translate(${x * radius * .55}px, ${-y * radius * .55}px)`;
    sendJoy(Number(x.toFixed(4)), Number(y.toFixed(4)));
  };
  area.addEventListener("pointerdown", (event) => { area.setPointerCapture(event.pointerId); update(event); });
  area.addEventListener("pointermove", (event) => { if (area.hasPointerCapture(event.pointerId)) update(event); });
  const release = () => {
    if (component.config.spring_return !== false) knob.style.transform = "translate(0, 0)";
    send({ type: "joystick", component_id: component.id, payload: { x: 0, y: 0 } });
  };
  area.addEventListener("pointerup", release);
  area.addEventListener("pointercancel", release);
  return card;
}

function renderSensor(component) {
  const available = hasPermission("sensor.stream") && window.isSecureContext && ("DeviceOrientationEvent" in window || "DeviceMotionEvent" in window);
  if (!available) {
    const reason = !hasPermission("sensor.stream") ? "センサー送信権限がありません。" : !window.isSecureContext ? "端末センサーはHTTPS接続でのみ利用できます。" : "このブラウザは端末センサーAPIに対応していません。";
    return state.bootstrap.server.hide_unsupported ? null : unsupportedCard(component.label || "端末センサー", reason);
  }
  const card = componentCard(component.label || "端末センサー");
  card.insertAdjacentHTML("beforeend", `<div class="sensor-state"><div><small>α</small><strong data-alpha>—</strong></div><div><small>β</small><strong data-beta>—</strong></div><div><small>γ</small><strong data-gamma>—</strong></div></div><div class="transfer-actions"><button type="button" data-start-sensor>センサーを開始</button></div><p class="fine-print">ブラウザの権限確認は開始時に一度だけ表示されます。</p>`);
  const button = card.querySelector("[data-start-sensor]");
  let active = false;
  button.addEventListener("click", async () => {
    if (active) {
      stopSensor(component.id);
      active = false;
      button.textContent = "センサーを開始";
      return;
    }
    try {
      await requestSensorPermission();
      startOrientationSensor(component, card);
      active = true;
      button.textContent = "センサーを停止";
    } catch (error) {
      active = false;
      button.textContent = "センサーを開始";
      toast(error.message || "センサーを開始できません。", true);
    }
  });
  return card;
}

async function requestSensorPermission() {
  for (const eventClass of [globalThis.DeviceOrientationEvent, globalThis.DeviceMotionEvent]) {
    if (typeof eventClass?.requestPermission === "function") {
      const result = await eventClass.requestPermission();
      if (result !== "granted") throw new Error("センサー権限が許可されませんでした。");
    }
  }
}

function startOrientationSensor(component, card) {
  stopSensor(component.id);
  const sendSensor = throttle((payload) => send({ type: "sensor", component_id: component.id, payload }), 1000 / Math.min(30, component.config.rate_hz || 30));
  const handler = (event) => {
    const payload = { alpha: event.alpha ?? 0, beta: event.beta ?? 0, gamma: event.gamma ?? 0 };
    card.querySelector("[data-alpha]").textContent = payload.alpha.toFixed(1);
    card.querySelector("[data-beta]").textContent = payload.beta.toFixed(1);
    card.querySelector("[data-gamma]").textContent = payload.gamma.toFixed(1);
    sendSensor(payload);
  };
  addEventListener("deviceorientation", handler);
  state.sensorStops.set(component.id, () => removeEventListener("deviceorientation", handler));
}

function stopSensor(componentId) {
  state.sensorStops.get(componentId)?.();
  state.sensorStops.delete(componentId);
}
function stopAllSensors() { for (const id of [...state.sensorStops.keys()]) stopSensor(id); }

function renderFeedback(component) {
  const card = componentCard(component.label || "状態");
  card.dataset.feedbackComponent = "true";
  renderFeedbackRows(card, component.config.max_items || 5);
  return card;
}

function renderFeedbackRows(card, maxItems = 5) {
  let list = card.querySelector(".feedback-list");
  if (!list) { list = document.createElement("div"); list.className = "feedback-list"; card.append(list); }
  list.replaceChildren();
  const items = state.feedback.slice(0, maxItems);
  if (!items.length) {
    list.innerHTML = '<p class="fine-print">操作結果がここに表示されます。</p>';
    return;
  }
  for (const item of items) {
    const row = document.createElement("div");
    row.className = `feedback-row${item.kind === "error" ? " error" : ""}`;
    const quality = { observed: "確認済み", assumed: "推定", best_effort: "実行要求", unknown: "未確認" }[item.quality] || "";
    row.innerHTML = `<span class="status-dot"></span><span>${escapeHtml(item.message)}${quality ? `<small class="quality-label">${quality}</small>` : ""}</span><time>${item.time}</time>`;
    list.append(row);
  }
}

function refreshFeedbackComponents() {
  document.querySelectorAll("[data-feedback-component]").forEach((card) => renderFeedbackRows(card));
}

function addFeedback(message, kind = "ok", quality = "") {
  state.feedback.unshift({ message, kind, quality, time: new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) });
  state.feedback = state.feedback.slice(0, 20);
  refreshFeedbackComponents();
}

function unsupportedCard(label, reason) {
  const card = componentCard(label || "利用できない部品");
  card.classList.add("unsupported-card");
  card.insertAdjacentHTML("beforeend", `<p>${escapeHtml(reason)}</p>`);
  return card;
}

function componentCard(label) {
  const card = document.createElement("section");
  card.className = "component-card";
  card.innerHTML = `<div class="component-heading"><h2>${escapeHtml(label || "部品")}</h2></div>`;
  return card;
}

async function selectProfile(profileId) {
  state.bootstrap.device.active_profile_id = profileId;
  state.activeWorkspaceId = state.bootstrap.profiles.find((item) => item.id === profileId)?.workspaces[0]?.id || null;
  profileDialog.close();
  send({ type: "profile_select", profile_id: profileId });
  renderAll();
}

function sendAction(presetId, value = null, variables = null, options = {}) {
  if (options.buttonAction && state.buttonActionRequestId) return null;
  const requestId = uid();
  const metadata = {
    presetId,
    stateKey: options.stateKey || null,
    settleElement: options.settleElement || null,
    buttonAction: Boolean(options.buttonAction),
  };
  state.actionRequests.set(requestId, metadata);
  if (metadata.stateKey) state.latestStateRequest.set(metadata.stateKey, requestId);
  if (metadata.buttonAction) {
    state.buttonActionRequestId = requestId;
    setButtonActionLock(metadata.settleElement);
  }
  const sent = send({ type: "action", request_id: requestId, preset_id: presetId, ...(value !== null ? { value } : {}), ...(variables ? { variables } : {}) });
  if (!sent) settleActionRequest(requestId, "error");
  return requestId;
}

function setButtonActionLock(activeElement = null) {
  document.querySelectorAll(".action-tile").forEach((button) => {
    if (button === activeElement) {
      clearTimeout(button._outcomeTimer);
      button.classList.remove("result-success", "result-error", "result-question");
    }
    button.disabled = true;
    button.classList.toggle("pending", button === activeElement);
    button.classList.toggle("input-locked", button !== activeElement);
    if (button === activeElement) {
      button.setAttribute("aria-busy", "true");
      if (button.dataset.actionType === "recording.toggle") {
        const stopping = state.bootstrap?.state?.recording === true;
        button.classList.add("recording-confirming");
        const status = button.querySelector(".tile-recording-status");
        if (status) status.textContent = stopping ? "停止確認中…" : "開始確認中…";
      }
    }
  });
}

function clearButtonActionLock() {
  state.buttonActionRequestId = null;
  document.querySelectorAll(".action-tile").forEach((button) => {
    button.disabled = false;
    button.classList.remove("pending", "input-locked", "recording-confirming");
    button.removeAttribute("aria-busy");
  });
  updateRecordingIndicators();
}

function send(payload) {
  if (state.ws?.readyState !== WebSocket.OPEN) {
    toast("PCとの接続が一時停止しています。", true);
    return false;
  }
  state.ws.send(JSON.stringify(payload));
  return true;
}

function connectWebSocket() {
  clearTimeout(state.reconnectTimer);
  clearInterval(state.heartbeatTimer);
  clearTimeout(state.wsConnectTimer);
  // Safari can report a freshly opened QR destination as hidden during the
  // camera-to-browser handoff. Authentication has already succeeded here, so
  // start the first socket even before the first visibilitychange event.
  if (!state.sessionToken) return;
  const previousSocket = state.ws;
  state.ws = null;
  if (previousSocket?.readyState === WebSocket.OPEN || previousSocket?.readyState === WebSocket.CONNECTING) {
    previousSocket.close(4001, "Superseded");
  }
  const protocol = location.protocol === "https:" ? "wss:" : "ws:";
  const bootstrapped = Boolean(state.bootstrap);
  const ws = new WebSocket(
    `${protocol}//${location.host}/ws/mobile?session=${encodeURIComponent(state.sessionToken)}&bootstrapped=${bootstrapped ? "1" : "0"}`,
  );
  let bootstrapReceived = bootstrapped;
  state.ws = ws;
  state.wsConnectTimer = setTimeout(() => {
    if (state.ws === ws && (ws.readyState !== WebSocket.OPEN || !bootstrapReceived)) {
      ws.close(4002, "Connection timeout");
    }
  }, WS_CONNECT_TIMEOUT_MS);
  ws.addEventListener("open", () => {
    if (state.ws !== ws) return;
    if (bootstrapReceived) clearTimeout(state.wsConnectTimer);
    state.lastServerMessageAt = Date.now();
    state.reconnectAttempt = 0;
    if (bootstrapReceived) hideConnection();
    else setConnectionStatus("connecting");
    state.heartbeatTimer = setInterval(() => {
      if (Date.now() - state.lastServerMessageAt > HEARTBEAT_TIMEOUT_MS) {
        ws.close(4002, "Heartbeat timeout");
        return;
      }
      send({ type: "heartbeat" });
    }, HEARTBEAT_INTERVAL_MS);
  });
  ws.addEventListener("message", (event) => {
    if (state.ws !== ws) return;
    state.lastServerMessageAt = Date.now();
    let message;
    try {
      message = JSON.parse(event.data);
    } catch {
      ws.close(4002, "Invalid server message");
      return;
    }
    if (message.type === "bootstrap" || message.type === "connected") {
      bootstrapReceived = true;
      clearTimeout(state.wsConnectTimer);
      globalThis.PraxisBoot?.mark("bootstrap_complete");
    }
    handleMessage(message);
  });
  ws.addEventListener("close", (event) => {
    if (state.ws !== ws) return;
    state.ws = null;
    clearTimeout(state.wsConnectTimer);
    clearInterval(state.heartbeatTimer);
    settleAllActionRequests("error");
    stopAllSensors();
    resetKeyboardSession(undefined, { blur: true });
    if (!state.visible) return;
    if (event.code === 4401) {
      state.sessionToken = null;
      showConnection("セッションを更新しています", "保存済みの端末情報で再認証しています。", { connectionState: "reconnecting" });
      scheduleReconnect(0);
    } else if (event.code === 4403) {
      showConnection("QRコードが必要です", "PC側で端末が有効か確認し、新しいQRコードを読み取ってください。", { forget: true });
    } else if (event.code === 4409) {
      showConnection("別の端末が接続中です", "PCは同時に1台だけ接続できます。", { retry: true });
    } else if (event.code === 4001) {
      showConnection("別のタブへ接続を移しました", "同じ端末では最後に開いたタブだけを使用します。", { retry: true });
    } else if (event.code === 4000) {
      showConnection("PCから切断されました", "再接続する場合はボタンを押してください。", { retry: true, forget: true });
    } else {
      showConnection("一時的に切断されました", "PCと同じLAN、または同じTailscaleに接続されていることを確認してください。", { retry: true, forget: true, connectionState: "reconnecting" });
      scheduleReconnect();
    }
  });
  ws.addEventListener("error", () => ws.close());
}

function scheduleReconnect(delay = null) {
  clearTimeout(state.reconnectTimer);
  if (!state.visible) return;
  const backoff = Math.min(5000, 1000 * 2 ** Math.min(state.reconnectAttempt, 3));
  state.reconnectAttempt += 1;
  state.reconnectTimer = setTimeout(reconnect, delay ?? backoff);
}

async function reconnect() {
  clearTimeout(state.reconnectTimer);
  if (!state.visible || state.reconnectInFlight) return;
  state.reconnectInFlight = true;
  setConnectionStatus("reconnecting");
  try {
    if (!state.sessionToken) {
      const resumed = await resume(null);
      if (!resumed) {
        const error = new Error("保存済みの端末情報がありません。");
        error.status = 401;
        throw error;
      }
    } else {
      applyBootstrap(await api("/api/mobile/bootstrap"));
    }
    if (!state.bootstrap) applyBootstrap(await api("/api/mobile/bootstrap"));
    connectWebSocket();
  } catch (error) {
    if (error.status === 401 || error.status === 403) {
      showConnection("QRコードが必要です", "前回の認証から1時間を超えています。PC側で新しいQRコードを生成して読み取ってください。", { forget: true });
    } else {
      showConnection("PCへ再接続しています", "ネットワークの復帰を待っています。この画面のまま自動的に再試行します。", { retry: true, forget: Boolean(state.credentials), connectionState: "reconnecting" });
      scheduleReconnect();
    }
  } finally {
    state.reconnectInFlight = false;
  }
}

function syncRecordingClock(recording, pcElapsedMs = 0) {
  if (recording) {
    const elapsedMs = Math.max(0, Number(pcElapsedMs) || 0);
    if (!state.recordingStartedAt) {
      state.recordingStartedAt = Date.now() - elapsedMs;
    } else {
      const localElapsedMs = Date.now() - state.recordingStartedAt;
      if (elapsedMs > localElapsedMs + 250) {
        state.recordingStartedAt = Date.now() - elapsedMs;
      }
    }
    if (!state.recordingTimer) state.recordingTimer = setInterval(updateRecordingIndicators, 1000);
    return;
  }
  state.recordingStartedAt = null;
  clearInterval(state.recordingTimer);
  state.recordingTimer = null;
}

function formatRecordingElapsed() {
  const totalSeconds = Math.max(0, Math.floor((Date.now() - state.recordingStartedAt) / 1000));
  const hours = Math.floor(totalSeconds / 3600);
  const minutes = Math.floor((totalSeconds % 3600) / 60);
  const seconds = totalSeconds % 60;
  return hours
    ? `${hours}:${String(minutes).padStart(2, "0")}:${String(seconds).padStart(2, "0")}`
    : `${String(minutes).padStart(2, "0")}:${String(seconds).padStart(2, "0")}`;
}

function updateRecordingIndicators() {
  const recording = state.bootstrap?.state?.recording === true && Boolean(state.recordingStartedAt);
  const elapsed = recording ? formatRecordingElapsed() : "";
  document.querySelectorAll('.action-tile[data-action-type="recording.toggle"]').forEach((button) => {
    const label = button.dataset.defaultLabel || "録画";
    const status = button.querySelector(".tile-recording-status");
    button.classList.toggle("recording-active", recording);
    if (status) status.textContent = recording ? `録画中 ${elapsed}` : "";
    button.setAttribute("aria-label", recording ? `${label}、録画中 ${elapsed}` : label);
  });
}

function handleMessage(message) {
  switch (message.type) {
    case "bootstrap": applyBootstrap(message.payload); break;
    case "haptic_test": {
      const hapticStatus = mobileHaptics.status?.() || { supported: false, mode: "none" };
      const userActivated = navigator.userActivation?.hasBeenActive ?? true;
      const accepted = hapticStatus.supported && userActivated
        ? mobileHaptics.trigger("diagnostic")
        : false;
      send({
        type: "haptic_test_result",
        request_id: message.request_id,
        supported: hapticStatus.supported,
        accepted,
        user_activated: userActivated,
      });
      break;
    }
    case "action_result": handleActionResult(message.result); break;
    case "keyboard_value": {
      const input = state.activeKeyboardInput;
      if (!input || message.session_id !== state.activeKeyboardSessionId) break;
      const serverValue = String(message.text || "").replace(/\r\n?/g, "\n");
      let stateVersion = Number(message.state_version);
      if (!Number.isInteger(stateVersion) || stateVersion < 0) {
        // A pre-v2 PC process can keep serving newly updated static files until
        // it is restarted. Continue in ACK-less legacy mode for that session.
        input._syncProtocol = 1;
        stateVersion = Number.isInteger(input._stateVersion) ? input._stateVersion : 0;
      }
      if (
        Number.isInteger(input._lastAckedVersion)
        && stateVersion < input._lastAckedVersion
      ) break;
      if (input._syncTimer) clearTimeout(input._syncTimer);
      if (input._ackTimer) clearTimeout(input._ackTimer);
      input._syncTimer = null;
      input._ackTimer = null;
      if (input._composing) {
        // Finish the phone's IME composition first, then rebase that local tail
        // edit onto this newer authoritative desktop value.
        input._pendingServerValue = { text: serverValue, stateVersion };
        input._syncing = true;
        break;
      }
      const localEdit = input._syncing
        ? keyboardTailEdit(input._sentValue, input.value)
        : null;
      input.value = localEdit
        ? applyKeyboardTailEdit(serverValue, localEdit)
        : serverValue;
      input._sentValue = serverValue;
      input._stateVersion = stateVersion;
      input._lastAckedVersion = stateVersion;
      input._lastSentVersion = stateVersion;
      input._syncing = false;
      input._pendingServerValue = null;
      input.setSelectionRange(input.value.length, input.value.length);
      input._updateKeyboardDisplay?.();
      if (localEdit && (localEdit.deleteBefore || localEdit.text)) {
        input._syncKeyboardValue?.(null, { immediate: true });
      } else {
        const status = input.closest(".keyboard-card")?.querySelector("[data-keyboard-state]");
        if (status) status.textContent = message.source === "desktop" ? "PCから同期" : "同期済み";
      }
      break;
    }
    case "keyboard_edit_applied": {
      const input = state.activeKeyboardInput;
      if (!input || message.session_id !== state.activeKeyboardSessionId) break;
      const stateVersion = Number(message.state_version);
      if (!Number.isInteger(stateVersion) || stateVersion < 0) break;
      input._syncProtocol = 2;
      if (
        !Number.isInteger(input._lastAckedVersion)
        || stateVersion > input._lastAckedVersion
      ) {
        input._lastAckedVersion = stateVersion;
      }
      if (
        Number.isInteger(input._lastSentVersion)
        && stateVersion >= input._lastSentVersion
      ) {
        if (input._ackTimer) clearTimeout(input._ackTimer);
        input._ackTimer = null;
        const status = input.closest(".keyboard-card")?.querySelector("[data-keyboard-state]");
        if (status && !input._composing && !input._flushTimer) status.textContent = "同期済み";
      }
      break;
    }
    case "keyboard_reset": {
      if (message.session_id !== state.activeKeyboardSessionId) break;
      resetKeyboardSession(undefined, { blur: true, notify: false });
      if (message.reason === "conflict") {
        toast("PCとスマホで同時に変更されたため、安全のため同期をリセットしました。", true);
      } else if (message.reason === "edit_failed") {
        toast("PCへの文字反映を確認できなかったため、同期をリセットしました。", true);
      } else if (message.reason === "invalid_edit") {
        toast("不正な編集状態を検出したため、同期をリセットしました。", true);
      } else if (message.reason === "sync_failed") {
        toast("PC入力欄を再同期できなかったため、キーボードをリセットしました。", true);
      } else if (message.reason === "too_large") {
        toast("PC入力欄が20,000文字を超えたため、同期を終了しました。", true);
      } else {
        toast("PC側の入力先が変わったため、キーボードをリセットしました。");
      }
      break;
    }
    case "clipboard_value": {
      const transfer = document.querySelector(".transfer-text");
      if (transfer) transfer.value = message.text;
      addFeedback("PCのクリップボードを取得しました。", "ok");
      break;
    }
    case "error": {
      settleActionRequest(message.request_id, "error");
      if (String(message.request_id || "").startsWith("keyboard_")) {
        resetKeyboardSession(undefined, { blur: true, notify: false });
      }
      toast(message.message || "操作に失敗しました。", true);
      addFeedback(message.message || "操作に失敗しました。", "error");
      break;
    }
    case "config_changed": api("/api/mobile/bootstrap").then(applyBootstrap).catch((error) => toast(error.message, true)); break;
    case "busy": showConnection("別の端末が接続中です", message.message, { retry: true }); break;
  }
}

function handleActionResult(result) {
  const metadata = state.actionRequests.get(result.request_id);
  const isLatestState =
    !metadata?.stateKey || state.latestStateRequest.get(metadata.stateKey) === result.request_id;
  const isError = result.status === "error" || result.status === "unsupported";
  const outcome = result.status === "question" ? "question" : isError ? "error" : "success";
  settleActionRequest(result.request_id, isLatestState ? outcome : null);
  addFeedback(result.message, isError ? "error" : "ok", result.state_quality);
  if (!metadata?.buttonAction || isError) toast(result.message, isError);
  if (result.status === "question") {
    $("#questionMessage").textContent = result.message;
    questionDialog.showModal();
  }
  if (result.state && state.bootstrap && isLatestState) {
    Object.assign(state.bootstrap.state, result.state);
    updateStatefulControls();
  }
}

function settleActionRequest(requestId, outcome = null) {
  const metadata = state.actionRequests.get(requestId);
  state.actionRequests.delete(requestId);
  if (!metadata) return;
  if (metadata.buttonAction && state.buttonActionRequestId === requestId) clearButtonActionLock();
  settleInteractionElement(metadata.settleElement, outcome);
}

function settleAllActionRequests(outcome = null) {
  for (const requestId of [...state.actionRequests.keys()]) settleActionRequest(requestId, outcome);
}

function settleInteractionElement(element, outcome = null) {
  if (!element) return;
  delete element.dataset.interacting;
  element.classList.remove("pending");
  element.removeAttribute("aria-busy");
  if (outcome && element.matches?.(".action-tile")) showActionOutcome(element, outcome);
}

function showActionOutcome(element, outcome) {
  clearTimeout(element._outcomeTimer);
  element.classList.remove("result-success", "result-error", "result-question");
  element.classList.add(`result-${outcome}`);
  mobileHaptics.trigger(outcome === "success" ? "success" : "warning");
  element._outcomeTimer = setTimeout(() => {
    element.classList.remove("result-success", "result-error", "result-question");
  }, 720);
}

function toast(message, error = false) {
  const el = $("#toast");
  el.textContent = message;
  el.classList.toggle("error", error);
  el.classList.add("visible");
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => el.classList.remove("visible"), 2600);
}

function throttle(fn, interval) {
  let last = 0;
  let timer = null;
  let pending = null;
  const run = () => {
    if (!pending) return;
    const args = pending;
    pending = null;
    last = performance.now();
    timer = null;
    fn(...args);
  };
  const throttled = (...args) => {
    const now = performance.now();
    pending = args;
    if (now - last >= interval) run();
    else if (!timer) timer = setTimeout(run, interval - (now - last));
  };
  throttled.cancel = () => {
    if (timer) clearTimeout(timer);
    timer = null;
    pending = null;
  };
  throttled.flush = (...args) => {
    if (args.length) pending = args;
    if (timer) clearTimeout(timer);
    timer = null;
    run();
  };
  return throttled;
}

function iconGlyph(name = "") {
  const map = {
    camera: "◎", playpause: "▶︎", "speaker.slash": "◖", "speaker.wave.1": "−", "speaker.wave.3": "+",
    "record.circle": "●", lock: "▣", "rectangle.on.rectangle": "▱", "arrow.left": "←", "arrow.right": "→",
    "square.grid.2x2": "▦", "hand.point.up.left": "⌁", "macwindow.on.rectangle": "▤",
    "rectangle.lefthalf.inset.filled": "◧", "rectangle.righthalf.inset.filled": "◨",
    "arrow.up.left.and.arrow.down.right": "↗", "minus.rectangle": "▱", "slider.horizontal.3": "≡",
    "arrow.left.arrow.right": "↔", gyroscope: "◉", "dial.medium": "◌", "speaker.wave.2": "◕",
    keyboard: "⌨", terminal: "›_",
  };
  return map[name] || "•";
}

function iconMarkup(name = "") {
  if (String(name).startsWith("asset:")) {
    const filename = String(name).slice("asset:".length);
    return `<img src="/user-icons/${encodeURIComponent(filename)}" alt="" loading="lazy">`;
  }
  return escapeHtml(iconGlyph(name));
}

function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>'"]/g, (char) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", "'": "&#39;", '"': "&quot;" }[char]));
}
function formatBytes(bytes) {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 ** 2) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1024 ** 2).toFixed(1)} MB`;
}

$("#profileButton").addEventListener("click", () => profileDialog.showModal());
document.addEventListener("click", (event) => {
  const control = event.target.closest("button, .file-picker-label");
  const nativeHaptic = event.target.matches?.("[data-haptic-trigger]");
  if (control && !nativeHaptic && control.dataset.haptic !== "off" && !control.disabled && !control.classList.contains("busy") && control.dataset.suppressNextClick !== "true") {
    mobileHaptics.trigger(control.classList.contains("destructive") ? "warning" : "selection");
  }
}, true);
mobileHaptics.attach(document);
document.querySelectorAll("[data-close-dialog]").forEach((button) => button.addEventListener("click", () => button.closest("dialog").close()));
retryButton.addEventListener("click", () => {
  const hasPairToken = new URLSearchParams(location.search).has("t");
  if (!state.credentials && hasPairToken) initialize();
  else reconnect();
});
forgetButton.addEventListener("click", () => { clearCredentials(); location.href = "/"; });

document.addEventListener("visibilitychange", () => {
  state.visible = !document.hidden;
  if (!state.visible) {
    resetKeyboardSession(undefined, { blur: true });
    send({ type: "client_suspend" });
    state.ws?.close(1000, "suspend");
    stopAllSensors();
  } else reconnect();
});
addEventListener("pagehide", () => {
  resetKeyboardSession(undefined, { blur: true });
  send({ type: "client_suspend" });
  state.ws?.close(1000, "pagehide");
});

if ("serviceWorker" in navigator && window.isSecureContext) navigator.serviceWorker.register("/sw.js").catch(() => {});
initialize();
