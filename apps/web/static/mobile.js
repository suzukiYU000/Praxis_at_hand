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
  initializeInFlight: false,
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
const publicSite = document.documentElement.hasAttribute("data-public");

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
  if (/Android/i.test(navigator.userAgent)) return "Android device";
  return "Mobile device";
}

async function api(path, options = {}) {
  const { timeoutMs = API_TIMEOUT_MS, ...requestOptions } = options;
  const headers = new Headers(options.headers || {});
  if (state.sessionToken) headers.set("Authorization", `Bearer ${state.sessionToken}`);
  if (options.body && !(options.body instanceof FormData) && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), timeoutMs);
  let response;
  try {
    response = await fetch(path, { ...requestOptions, cache: "no-store", headers, signal: controller.signal });
  } catch (error) {
    if (controller.signal.aborted) {
      const timeoutError = new Error(`PC did not respond within ${timeoutMs / 1000} seconds.`);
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
    connected: "Connected",
    connecting: "Connecting…",
    reconnecting: "Reconnecting…",
    disconnected: "Offline",
  };
  const nextState = labels[connectionState] ? connectionState : "disconnected";
  connectionStatus.textContent = labels[nextState];
  $("#profileButton").setAttribute("aria-label",
    `${$("#serverName").textContent}. ${labels[nextState]}. Settings`);
  connectionStatus.dataset.state = nextState;
  const dot = $("#connectionDot");
  dot.classList.toggle("connected", nextState === "connected");
  dot.classList.toggle("reconnecting", nextState === "connecting" || nextState === "reconnecting");
}

function showConnection(title, message, { retry = false, forget = false, connectionState = "disconnected" } = {}) {
  if (!$("#codeForm").hidden && (title === "Connect your PC" || title === "Pairing not found")) {
    message = "On your PC, select Show code under Open Praxis.";
  }
  connectionTitle.textContent = title;
  connectionMessage.textContent = message;
  $("#app").inert = true;
  retryButton.textContent = "Reconnect";
  retryButton.hidden = !retry;
  forgetButton.hidden = !forget;
  $("#pairOptions").hidden = connectionState !== "disconnected";
  connectionScreen.classList.remove("hidden");
  setConnectionStatus(connectionState);
}

function hideConnection(connectionState = "connected") {
  connectionScreen.classList.add("hidden");
  if (!publicSite) $("#manualPairing").open = false;
  $("#app").inert = false;
  setConnectionStatus(connectionState);
}

async function initialize() {
  if (state.initializeInFlight) return;
  state.initializeInFlight = true;
  globalThis.PraxisBoot?.mark("initialize_started");
  showConnection("Connecting", "Checking your PC…", { connectionState: "connecting" });
  state.credentials = loadCredentials();
  const pairToken = state.codeToken || new URLSearchParams(location.search).get("t");
  try {
    let resumed = false;
    if (state.credentials) {
      try {
        resumed = await resume(pairToken);
      } catch (error) {
        if (error.status !== 401 && error.status !== 403) throw error;
        resumed = false;
      }
    }
    if (!resumed) {
      if (!pairToken) {
        const saved = Boolean(state.credentials);
        showConnection(saved ? "Pairing not found" : "Connect your PC",
          saved ? "Check this device on your PC or use a new Web QR."
            : "Show a new Web QR on your PC. Take a photo of just that code.",
          { retry: saved, forget: saved });
        return;
      }
      globalThis.PraxisBoot?.mark("pair_request");
      await pair(pairToken);
      globalThis.PraxisBoot?.mark("pair_complete");
    }
    state.codeToken = null;
    history.replaceState(null, "", "/mobile");
    if (!state.bootstrap) {
      const bootstrap = await api("/api/mobile/bootstrap");
      applyBootstrap(bootstrap);
    }
    globalThis.PraxisBoot?.mark("bootstrap_complete");
    connectWebSocket();
  } catch (error) {
    const busy = error.status === 409;
    const retryable = busy || !error.status || error.status >= 500;
    if (!retryable) state.codeToken = null;
    showConnection(busy ? "Another device is connected" : retryable ? "Reconnecting to PC" : "Connection failed",
      busy ? "Connecting when the other device disconnects." : retryable ? "Retrying. Keep this page open." : String(error.message || error),
      { retry: retryable || Boolean(state.credentials), forget: Boolean(state.credentials), connectionState: retryable ? "reconnecting" : "disconnected" });
    if (retryable) scheduleReconnect();
  } finally {
    state.initializeInFlight = false;
  }
}

function applyBootstrap(payload) {
  state.bootstrap = payload;
  $("#serverName").textContent = payload.server.name;

  const activeProfile = currentProfile();
  if (!activeProfile && payload.profiles.length) {
    payload.device.active_profile_id = payload.profiles[0].id;
  }
  const workspaceIds = visibleWorkspaces().map(item => item.id);
  if (!workspaceIds.includes(state.activeWorkspaceId)) state.activeWorkspaceId = workspaceIds[0] || null;
  renderAll();
  hideConnection(state.ws?.readyState === WebSocket.OPEN ? "connected" : "connecting");
}

function currentProfile() {
  if (!state.bootstrap) return null;
  return state.bootstrap.profiles.find((item) => item.id === state.bootstrap.device.active_profile_id) || state.bootstrap.profiles[0] || null;
}

function visibleWorkspaces() {
  // Hide the built-in tab only. Its controls still belong to the shortcut picker.
  return (currentProfile()?.workspaces || []).filter(item =>
    item.id !== "workspace_windows" &&
    (item.id !== "workspace_keyboard" || state.bootstrap.server.phone_keyboard !== false)
  );
}

function currentWorkspace() {
  const items = visibleWorkspaces();
  return items.find(item => item.id === state.activeWorkspaceId) || items[0] || null;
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

const motionSettings = {
  mouseSpeed: { reset: "#resetMouseSpeed", min: 0.1, max: 4 },
  mouseAcceleration: { reset: "#resetMouseAcceleration", min: 0, max: 1.5 },
  scrollSpeed: { reset: "#resetScrollSpeed", min: 0.1, max: 4 },
};

function setMotionSetting(name, value, save = false) {
  const { reset, min, max } = motionSettings[name];
  const acceleration = name === "mouseAcceleration";
  // A missing override follows the PC's own acceleration for each trackpad.
  const fallback = acceleration ? null : 1;
  const current = Number.isFinite(value) && value >= min && value <= max ? value : fallback;
  state[name] = current;
  const displayed = current ?? state.defaultAcceleration;
  const label = acceleration ? (displayed === 0 ? "Off" : displayed.toFixed(2)) : displayed.toFixed(1) + "×";
  $("#" + name).value = String(displayed);
  $("#" + name).setAttribute("aria-valuetext", label);
  $("#" + name + "Value").value = label;
  $(reset).disabled = current === fallback;
  if (!save) return;
  const key = "praxis." + name + "." + state.motionDevice;
  try {
    if (current === fallback) localStorage.removeItem(key);
    else localStorage.setItem(key, String(current));
  } catch { /* Keep the setting in memory when storage is unavailable. */ }
}

function renderMotionSettings(profile) {
  const pad = profile?.workspaces.flatMap(w => w.components).find(c => c.type === "touchpad");
  $("#mouseSpeedSetting").hidden = !pad || !hasPermission("input.pointer")
    || !state.bootstrap.capabilities.pointer_input?.supported;
  const device = state.bootstrap.device.id;
  const changed = state.motionDevice !== device;
  state.motionDevice = device;
  const base = Number(pad?.config?.acceleration ?? 0.15);
  state.defaultAcceleration = Number.isFinite(base) ? Math.min(1.5, Math.max(0, base)) : 0.15;
  for (const name of Object.keys(motionSettings)) {
    let value = state[name];
    if (changed) {
      value = null;
      try {
        const saved = localStorage.getItem("praxis." + name + "." + device);
        if (saved != null && saved.trim()) value = Number(saved);
      } catch {}
    }
    setMotionSetting(name, value);
  }
}

function renderProfileButton() {
  const profile = currentProfile();
  renderMotionSettings(profile);
  $("#profileName").textContent = profile?.name || "No profile";
  $("#pcVersion").textContent = state.bootstrap.server.version ? "Praxis PC v" + state.bootstrap.server.version : "";
  const mode = $("#controlsMode");
  mode.hidden = publicSite || !hasDesktopPad();
  mode.textContent = showAllControls ? "Shortcuts" : "All controls";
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

let showAllControls = false;

function hasDesktopPad() {
  const profile = currentProfile();
  return profile?.id === "profile_desktop" &&
    ["workspace_quick", "workspace_keyboard"].every((id) => profile.workspaces.some((w) => w.id === id)) &&
    profile.workspaces.find((w) => w.id === "workspace_pointer")?.components.some((c) => c.type === "touchpad") &&
    hasPermission("input.pointer") && state.bootstrap.capabilities.pointer_input?.supported;
}

function isCompactDesktop() {
  return !showAllControls && hasDesktopPad() &&
    ["workspace_quick", "workspace_keyboard", "workspace_pointer"].includes(state.activeWorkspaceId);
}

function renderShortcuts() {
  const profile = currentProfile();
  const presets = presetMap();
  const pad = profile.workspaces.find((w) => w.id === "workspace_pointer")
    .components.find((c) => c.type === "touchpad");
  const order = ["action_rotate_next", "action_screenshot", "action_window_left",
    "action_window_right", "action_window_max", "action_window_min"];
  const rank = (c) => {
    const index = order.indexOf(c.config.action_preset_id);
    return index === -1 ? order.length : index;
  };
  const choices = profile.workspaces.flatMap((w) => w.components)
    .filter((c) => c.type === "button" && actionAvailable(presets.get(c.config.action_preset_id)))
    .sort((a, b) => rank(a) - rank(b))
    .map((c) => {
      const id = c.config.action_preset_id;
      if ((id === "action_window_left" && c.label === "Left") ||
          (id === "action_window_right" && c.label === "Right")) {
        return { ...c, label: "Snap " + c.label.toLowerCase() };
      }
      return c;
    });
  const key = "praxis.pins." + state.bootstrap.device.id;
  let selected = [];
  try {
    const saved = JSON.parse(localStorage.getItem(key));
    if (Array.isArray(saved)) selected = choices.filter((item) => saved.includes(item.id));
  } catch { /* Storage may be unavailable in private browsing. */ }
  const shared = !publicSite && Array.isArray(state.bootstrap.shortcuts);
  const pins = shared ? state.bootstrap.shortcuts : [];
  const visible = (selected.length ? selected : choices).slice(0, 6);
  workspaceEl.classList.add("shortcut-view");
  $("#workspaceTitle").textContent = "Shortcuts";
  const panel = document.createElement("section");
  panel.className = "shortcut-sheet";
  panel.innerHTML = '<header><h2>Shortcuts</h2><button class="text-button" type="button">Edit</button></header><div class="shortcut-grid"></div>';
  const grid = panel.querySelector(".shortcut-grid");
  if (pins.length) {
    for (const pin of pins) {
      const component = choices.find(item => item.id === pin.id);
      if (component) {
        grid.append(renderButton({ ...component, label: pin.label || component.label },
          presets.get(component.config.action_preset_id)));
      } else if (pin.id.startsWith("app:") && !pin.missing) {
        const tile = renderButton({ label: pin.label, icon: "app", config: {} }, {
          id: pin.id, name: pin.label, action_type: "app.launch", required_permission: "action.execute",
          enabled: true, support: { supported: true },
        });
        if (pin.icon_png) {
          const image = document.createElement("img");
          image.alt = "";
          image.src = "data:image/png;base64," + pin.icon_png;
          tile.querySelector(".tile-icon").replaceChildren(image);
        }
        grid.append(tile);
      } else {
        const missing = document.createElement("button");
        missing.className = "action-tile";
        missing.disabled = true;
        missing.textContent = "Unavailable";
        grid.append(missing);
      }
    }
  } else {
    for (const item of visible) grid.append(renderButton(item, presets.get(item.config.action_preset_id)));
    if (!choices.length) grid.innerHTML = shared ? "<p>Choose Edit to add a PC app.</p>" : "<p>No shortcuts available. Check permissions on the PC.</p>";
  }
  const edit = panel.querySelector("button");
  edit.disabled = !shared && !choices.length;
  edit.addEventListener("click", () => {
    if (!shared) return editShortcuts(key, choices, visible, state.bootstrap.revision);
    const device = state.bootstrap.device.id;
    PraxisShortcuts.open("/api/mobile/shortcuts", {
      api, initial: selected.map(c => c.id),
      saved: payload => {
        if (state.bootstrap.device.id !== device) return;
        applyBootstrap(payload);
        toast("Shortcuts saved on PC.");
      },
    });
  });
  workspaceEl.append(renderTouchpad(pad), panel);
}

function editShortcuts(key, choices, visible, revision) {
  const dialog = $("#editPins");
  const list = $("#pinChoices");
  const save = $("#savePins");
  const draft = new Set(visible.map((c) => c.id));
  list.replaceChildren();
  const sync = () => {
    $("#pinCount").textContent = draft.size + " / 6";
    save.disabled = !draft.size || draft.size > 6;
    for (const input of list.querySelectorAll("input")) {
      input.disabled = !input.checked && draft.size >= 6;
    }
  };
  for (const action of choices) {
    const entry = document.createElement("label");
    const input = document.createElement("input");
    input.type = "checkbox";
    input.checked = draft.has(action.id);
    input.addEventListener("change", () => {
      if (input.checked) draft.add(action.id);
      else draft.delete(action.id);
      sync();
    });
    entry.append(input, document.createTextNode(action.label || presetMap().get(action.config.action_preset_id).name));
    list.append(entry);
  }
  sync();
  dialog.onclose = () => { save.onclick = null; list.replaceChildren(); };
  save.onclick = () => {
    if (state.bootstrap?.revision !== revision) {
      dialog.close();
      toast("Controls changed. Open Edit again.");
      return;
    }
    try { localStorage.setItem(key, JSON.stringify([...draft])); }
    catch { toast("Cannot save shortcuts on this device."); return; }
    dialog.close();
    renderAll();
  };
  dialog.showModal();
}

function renderWorkspaceTabs() {
  const workspaces = visibleWorkspaces();
  const compact = isCompactDesktop();
  const items = compact
    ? ["workspace_pointer", "workspace_keyboard", "workspace_quick"]
        .map(id => workspaces.find(item => item.id === id)).filter(Boolean)
    : workspaces;
  tabsEl.replaceChildren();
  tabsEl.classList.toggle("many-tabs", items.length > 5);
  tabsEl.hidden = items.length <= 1;
  if (tabsEl.hidden) return;
  for (const item of items) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = `workspace-tab${item.id === state.activeWorkspaceId ? " active" : ""}`;
    if (item.id === state.activeWorkspaceId) button.setAttribute("aria-current", "page");
    const label = compact && item.id === "workspace_quick" ? "Shortcuts" : item.name;
    button.innerHTML = `<span class="tab-glyph" aria-hidden="true">${iconMarkup(item.icon)}</span><span>${escapeHtml(label)}</span>`;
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
  workspaceEl.querySelectorAll(".touchpad").forEach((pad) => pad.cancelGesture?.());
  workspaceEl.replaceChildren();
  workspaceEl.classList.remove("shortcut-view");
  workspaceEl.scrollTop = 0;
  workspaceEl.classList.remove("touchpad-workspace");
  $("#workspaceTitle").textContent = workspace?.name || "No workspace";
  if (!workspace) {
    const empty = document.createElement("div");
    empty.className = "component-card size-full";
    empty.innerHTML = "<p>Add a profile and workspace on your PC.</p>";
    workspaceEl.append(empty);
    return;
  }
  if (isCompactDesktop() && workspace.id === "workspace_quick") {
    renderShortcuts();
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
    empty.innerHTML = "<p>No controls available.</p>";
    workspaceEl.append(empty);
  }
  updateTouchpadLayout();
}

function updateTouchpadLayout() {
  const children = [...workspaceEl.children];
  const controls = children.filter((child) => !child.dataset.feedbackComponent);
  const padOnly = controls.length === 1 && controls[0].classList.contains("touchpad");
  const hideEmpty = controls.length > 0 && !state.feedback.length;
  for (const child of children) {
    if (child.dataset.feedbackComponent) child.hidden = hideEmpty;
  }
  workspaceEl.classList.toggle("touchpad-workspace", padOnly && (hideEmpty || children.length === 1));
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
    if (status) status.textContent = "Ready";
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
    ? "Keyboard permission required."
    : !hasPermission("clipboard.read")
      ? "Allow clipboard reading to sync text."
      : !hasPermission("clipboard.write")
        ? "Allow clipboard writing to sync text."
        : !keyboardCapability.supported
          ? keyboardCapability.reason || "Keyboard unavailable."
          : !clipboardCapability.supported
            ? clipboardCapability.reason || "Cannot sync text."
            : "";
  if (unavailableReason) {
    return state.bootstrap.server.hide_unsupported
      ? null
      : unsupportedCard(component.label, unavailableReason);
  }
  const card = componentCard(component.label || "Keyboard");
  card.classList.add("keyboard-card");
  card.innerHTML += `
    <p class="keyboard-instructions">Select a text field on your PC, then type below.</p>
    <textarea class="keyboard-input" rows="5" maxlength="20000" inputmode="text" enterkeyhint="enter" autocomplete="on" autocapitalize="sentences" autocorrect="on" spellcheck="true" wrap="soft" aria-label="Text to send to PC" placeholder="${escapeHtml(component.config.placeholder || "Type here")}"></textarea>
    <div class="keyboard-footer">
      <span class="keyboard-state" data-keyboard-state>Ready</span>
      <span data-keyboard-count>0 characters</span>
      <button class="keyboard-resync" type="button">Sync again</button>
      <button class="keyboard-done" type="button">Done</button>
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
    count.textContent = `${splitGraphemes(input.value).length} characters`;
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
      toast("Could not confirm input. Sync reset.", true);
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
        status.textContent = "Sending…";
        startAckTimer();
      } else {
        status.textContent = "Sent";
      }
    }
  };
  const syncValue = (event = null, { immediate = false } = {}) => {
    input._updateKeyboardDisplay();
    // Injecting every provisional IME candidate makes the desktop race a
    // sequence of Backspaces. Keep composition realtime on the phone, then
    // send the finalized candidate once composition has ended.
    if (input._composing || event?.isComposing) {
      status.textContent = "Composing";
      return;
    }
    if (input._syncing) {
      status.textContent = "Syncing…";
      return;
    }
    status.textContent = "Typing";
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
    status.textContent = "Syncing…";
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
      toast("Sync timed out. Select the text field again.", true);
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
    status.textContent = "Composing";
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
    status.textContent = "Ready";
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
    return unsupportedCard(component.label, preset?.support?.reason || "Action unavailable.");
  }
  const button = document.createElement("button");
  button.type = "button";
  button.className = "action-tile";
  button.dataset.actionType = preset.action_type;
  button.dataset.presetId = preset.id;
  button.dataset.defaultLabel = component.label || preset.name;
  button.style.setProperty("--hold-duration", `${component.config.hold_ms || 800}ms`);
  button.innerHTML = `<span class="tile-icon" aria-hidden="true">${iconMarkup(component.icon)}</span><span class="tile-label">${escapeHtml(component.label || preset.name)}</span><span class="tile-recording-status" aria-hidden="true"></span><span class="tile-result" aria-hidden="true"></span><span class="hold-progress"></span>`;
  if (component.icon === "rectangle.lefthalf.inset.filled") button.classList.add("snap-left");
  const interaction = component.config.interaction || "tap";
  const invoke = () => {
    if (state.buttonActionRequestId || button.classList.contains("pending")) return;
    const stateKey = preset.action_type === "recording.toggle"
      ? "recording"
      : preset.action_type.startsWith("audio.") ? "volume" : null;
    sendAction(preset.id, null, null, { stateKey, settleElement: button, buttonAction: true });
  };
  if (interaction === "toggle") button.setAttribute("aria-pressed", "false");
  if (interaction === "long_press") {
    const hint = document.createElement("span");
    hint.className = "hold-hint";
    hint.textContent = "Hold";
    button.append(hint);
    button.setAttribute("aria-label", `${button.dataset.defaultLabel}. Press and hold`);
    attachLongPress(button, invoke);
  }
  else attachIntentionalTap(button, invoke);
  return button;
}

function attachIntentionalTap(button, callback, { onTouchRelease = false, onHold = null } = {}) {
  const rejectAfterMs = 600;
  const maxTravelPx = 10;
  let contact = null;
  let suppressClickUntil = 0;

  const finish = (event, cancelled = false) => {
    if (!contact || event.pointerId !== contact.pointerId) return;
    clearTimeout(contact.timer);
    const heldTooLong = contact.rejected || performance.now() - contact.startedAt >= rejectAfterMs;
    const rejected = cancelled || contact.moved || heldTooLong ||
      Math.hypot(event.clientX - contact.startX, event.clientY - contact.startY) > maxTravelPx;
    contact = null;
    // A browser can omit the synthesized click just after a fast swipe. For
    // trackpad controls, handle release directly and ignore the follow-up click.
    if (onTouchRelease) {
      suppressClickUntil = performance.now() + 800;
      if (!rejected) callback();
      return;
    }
    if (rejected) {
      suppressClickUntil = performance.now() + 800;
      button.dataset.suppressNextClick = "true";
      setTimeout(() => delete button.dataset.suppressNextClick, 820);
    }
  };

  button.addEventListener("pointerdown", (event) => {
    if (event.pointerType !== "touch" && event.pointerType !== "pen" &&
        !(onHold && event.pointerType === "mouse" && event.button === 0)) return;
    if (onTouchRelease && !event.isPrimary) return;
    if (onHold) button.setPointerCapture?.(event.pointerId);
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
      if (onHold) {
        if (!contact.moved && button.isConnected !== false && !document.hidden) onHold();
        return;
      }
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
  if (onHold) button.addEventListener("lostpointercapture", (event) => finish(event, true));
  button.addEventListener("contextmenu", (event) => event.preventDefault());
  button.addEventListener("click", (event) => {
    // Keyboard and assistive technology clicks have no preceding touch.
    if (onTouchRelease && !event.detail && !event.pointerType) return callback();
    const touchClick = event.pointerType === "touch" || event.pointerType === "pen";
    if ((onTouchRelease && touchClick) || performance.now() < suppressClickUntil) {
      event.preventDefault();
      event.stopPropagation();
      delete button.dataset.suppressNextClick;
      return;
    }
    callback();
  });
  return () => {
    if (contact) {
      clearTimeout(contact.timer);
      contact = null;
      suppressClickUntil = performance.now() + 800;
    }
  };
}

function attachLongPress(button, callback) {
  let timer = null;
  let completed = false;
  const start = (event) => {
    event.preventDefault();
    if (timer !== null) return;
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
    if (timer === null) return;
    clearTimeout(timer);
    timer = null;
    button.classList.remove("holding");
    if (!completed) mobileHaptics.trigger("selection");
  };
  button.addEventListener("keydown", (event) => {
    if (!event.repeat && (event.key === " " || event.key === "Enter")) start(event);
  });
  button.addEventListener("keyup", (event) => {
    if (event.key === " " || event.key === "Enter") cancel();
  });
  button.addEventListener("blur", cancel);
  button.addEventListener("pointerdown", start);
  button.addEventListener("pointerup", cancel);
  button.addEventListener("pointercancel", cancel);
  button.addEventListener("pointerleave", cancel);
}

function attachTrackpadExit(button, exit) {
  const duration = 1000;
  button.style.setProperty("--exit-hold", duration + "ms");
  let hold = null;
  function cancel() {
    if (!hold) return;
    clearTimeout(hold.timer);
    hold.listeners.abort();
    hold = null;
    button.classList.remove("holding");
  }
  button.addEventListener("pointerdown", event => {
    if (hold || !event.isPrimary || event.button !== 0 || button.hidden) return;
    const { pointerId, clientX, clientY } = event;
    const listeners = new AbortController();
    const options = { signal: listeners.signal };
    button.setPointerCapture(pointerId);
    button.classList.add("holding");
    button.addEventListener("pointermove", move => {
      if (move.pointerId !== pointerId) return;
      const box = button.getBoundingClientRect();
      if (Math.hypot(move.clientX - clientX, move.clientY - clientY) > 10 ||
          move.clientX < box.left || move.clientX > box.right ||
          move.clientY < box.top || move.clientY > box.bottom) cancel();
    }, options);
    for (const name of ["pointerup", "pointercancel", "lostpointercapture"]) {
      button.addEventListener(name, end => { if (end.pointerId === pointerId) cancel(); }, options);
    }
    document.addEventListener("pointerdown", cancel, { ...options, capture: true });
    document.addEventListener("visibilitychange", cancel, options);
    window.addEventListener("blur", cancel, options);
    window.addEventListener("pagehide", cancel, options);
    const timer = setTimeout(() => {
      cancel();
      if (!button.isConnected || button.hidden || document.hidden || $("#app").inert) return;
      exit();
      mobileHaptics.trigger("success");
    }, duration);
    hold = { listeners, timer };
  });
  // A completed hold reveals the PC name underneath the finger. Suppress the
  // compatibility click at touchend before it can open Settings on that button.
  button.addEventListener("touchstart", event => event.preventDefault(), { passive: false });
  button.addEventListener("contextmenu", event => event.preventDefault());
  button.addEventListener("click", event => {
    event.preventDefault();
    // Keyboard and assistive technologies can activate without a timed gesture.
    if (event.detail === 0 && !event.pointerType && !button.hidden && confirm("Exit full screen?")) exit();
  });
  return cancel;
}

function renderTouchpad(component) {
  if (!hasPermission("input.pointer") || !state.bootstrap.capabilities.pointer_input?.supported) {
    return state.bootstrap.server.hide_unsupported ? null : unsupportedCard(component.label, state.bootstrap.capabilities.pointer_input?.reason || "Pointer unavailable.");
  }
  const card = document.createElement("section");
  card.className = "component-card touchpad";
  card.setAttribute("aria-label", component.label || "Trackpad");
  let rotation = normalizeTrackpadRotation(component.config.rotation_degrees);
  card.innerHTML = `
    <div class="trackpad-edge-guard trackpad-edge-guard-top" aria-hidden="true"></div>
    <div class="trackpad-edge-guard trackpad-edge-guard-bottom" aria-hidden="true"></div>
    <div class="trackpad-face">
      <div class="trackpad-toolbar">
        <output data-trackpad-rotation>Angle ${rotation}°</output>
        <button type="button" data-trackpad-rotate aria-label="Rotate by 90 degrees">Rotate 90°</button>
        <button type="button" data-trackpad-maximize>Full screen</button>
        <button type="button" data-trackpad-exit data-haptic="off" aria-label="Hold to exit full screen for one second" hidden>Hold to exit</button>
      </div>
      <div class="touchpad-brand" aria-hidden="true">
        <img src="/static/praxis-trackpad-mark.png?v=2" alt="" draggable="false">
      </div>
      <div class="touchpad-hint" aria-hidden="true">
        <span>Hold Left click to select</span><span class="selection-hint">Lift and swipe again to extend</span>
      </div>
      <div class="trackpad-actions" role="group" aria-label="Mouse and text selection">
        <button type="button" data-trackpad-left data-haptic="off" aria-label="Left click. Hold to select" aria-pressed="false">Left click</button>
        <button type="button" data-trackpad-right data-haptic="off">Right click</button>
      </div>
    </div>`;
  const rotationOutput = card.querySelector("[data-trackpad-rotation]");
  const rotateButton = card.querySelector("[data-trackpad-rotate]");
  const maximizeButton = card.querySelector("[data-trackpad-maximize]");
  const exitButton = card.querySelector("[data-trackpad-exit]");
  const updateOrientation = () => {
    const guarded = rotation === 90 || rotation === 270;
    // Only rotate the UI. Pointer deltas and edge rejection use the unrotated card.
    card.style.setProperty("--trackpad-rotation", `${-rotation}deg`);
    rotationOutput.textContent = `Angle ${rotation}°`;
    card.classList.toggle("edge-guarded", guarded);
    card.setAttribute("aria-label", `${component.label || "Trackpad"}${guarded ? ". Use the middle 60 percent. The edges are disabled." : ""}`);
  };
  updateOrientation();
  rotateButton.addEventListener("click", () => {
    card.cancelGesture();
    rotation = (rotation + 90) % 360;
    updateOrientation();
  });
  const setMaximized = maximized => {
    const transferFocus = document.activeElement === (maximized ? maximizeButton : exitButton);
    card.cancelGesture();
    card.classList.toggle("maximized", maximized);
    maximizeButton.hidden = maximized;
    exitButton.hidden = !maximized;
    if (transferFocus) (maximized ? exitButton : maximizeButton).focus({ preventScroll: true });
  };
  maximizeButton.addEventListener("click", () => setMaximized(true));
  const cancelExit = attachTrackpadExit(exitButton, () => setMaximized(false));
  const cancelGesture = attachTouchpad(card, component.config, () => rotation);
  card.cancelGesture = () => {
    cancelExit();
    cancelGesture();
  };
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
  const isGuardedEdge = (event) => {
    const rotation = getRotation();
    if (rotation !== 90 && rotation !== 270) return false;
    const bounds = element.getBoundingClientRect();
    // At 90°/270°, the surface's top/bottom become the user's left/right.
    const y = event.clientY - bounds.top;
    return y < bounds.height * 0.2 || y > bounds.height * 0.8;
  };
  const pointers = new Map();
  let gestureStart = 0;
  let gestureMaxPointers = 0;
  let gestureCancelled = false;
  let moved = 0;
  let dragTimer = null;
  let dragging = false;
  const leftButton = element.querySelector("[data-trackpad-left]");
  const rightButton = element.querySelector("[data-trackpad-right]");
  const canCopy = Boolean(state.bootstrap?.server?.copy_selection);
  let selection = null;
  let selectionTimer = null;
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
      sensitivity: Math.min(4, Math.max(0.1, (config.sensitivity || 1) * (state.mouseSpeed ?? 1))),
      acceleration: state.mouseAcceleration ?? config.acceleration ?? 0.15,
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
    if (selection) {
      clearTimeout(selectionTimer);
      selection.abort();
      selection = null;
      element.classList.remove("selecting");
      leftButton.textContent = "Left click";
      leftButton.setAttribute("aria-label", "Left click. Hold to select");
      leftButton.setAttribute("aria-pressed", "false");
      rightButton.textContent = "Right click";
      rightButton.disabled = false;
    }
    if (dragging && state.ws?.readyState === WebSocket.OPEN) send({ type: "pointer_up", button: "left" });
    dragging = false;
    element.classList.remove("dragging");
  };
  // Only a hold on Left click keeps the PC button down between swipes. A regular
  // long press still releases as soon as the finger leaves the pad.
  const scheduleSelectionRelease = () => {
    clearTimeout(selectionTimer);
    selectionTimer = setTimeout(cancelGesture, 30000);
  };
  const startSelection = () => {
    if (dragging || pointers.size || !send({ type: "pointer_down", button: "left" })) return;
    dragging = true;
    selection = new AbortController();
    const options = { signal: selection.signal };
    // WebKit focuses the parent workspace when the bare pad is touched.
    const cancelOutside = event => {
      if (event.type === "focusin" && event.target === workspaceEl) return;
      if (!element.contains(event.target)) cancelGesture();
    };
    document.addEventListener("pointerdown", cancelOutside, { ...options, capture: true });
    document.addEventListener("focusin", cancelOutside, options);
    document.addEventListener("visibilitychange", cancelGesture, { ...options, capture: true });
    window.addEventListener("blur", cancelGesture, options);
    window.addEventListener("pagehide", cancelGesture, { ...options, capture: true });
    state.ws.addEventListener("close", cancelGesture, options);
    scheduleSelectionRelease();
    leftButton.textContent = "Done";
    leftButton.setAttribute("aria-label", "Done");
    leftButton.setAttribute("aria-pressed", "true");
    if (canCopy) rightButton.textContent = "Copy";
    else rightButton.disabled = true;
    element.classList.add("selecting", "dragging");
    mobileHaptics.trigger("selection");
  };
  const cancelLeft = attachIntentionalTap(leftButton, () => {
    if (selection) cancelGesture();
    else if (!pointers.size && !dragging) send({ type: "pointer_click", button: "left" });
  }, { onTouchRelease: true, onHold: startSelection });
  leftButton.addEventListener("keydown", event => {
    if (event.shiftKey && event.key === "Enter") {
      event.preventDefault();
      startSelection();
    }
  });
  const cancelRight = attachIntentionalTap(rightButton, () => {
    if (pointers.size) return;
    if (selection && canCopy) {
      cancelGesture();
      send({ type: "copy_selection", request_id: uid("copy") });
    } else if (!dragging) send({ type: "pointer_click", button: "right" });
  }, { onTouchRelease: true });

  interactionTarget.addEventListener("pointerdown", (event) => {
    // Toolbar taps belong to their buttons, including the iOS haptic switch
    // inside each button. Capturing them here steals their click event.
    if (event.target.closest(".trackpad-toolbar, .trackpad-actions")) return;
    // Ignore resting thumbs for their entire contact, including multi-touch.
    if (isGuardedEdge(event)) return;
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
    if (selection) {
      clearTimeout(selectionTimer);
    } else if (gestureMaxPointers === 1) {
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
    if (isGuardedEdge(event)) {
      end(event, false);
      return;
    }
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
      if (!selection) startInertiaWatch();
    } else if (gestureMaxPointers === 2 && pointers.size === 2) {
      resetInertia();
      const speed = state.scrollSpeed ?? 1;
      send({ type: "scroll", dx: delta.x / 12 * speed, dy: -delta.y / 12 * (config.scroll_sensitivity || 1) * speed });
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
    if (wasDragging && !selection) releaseDrag();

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
    if (selection) scheduleSelectionRelease();
  };
  interactionTarget.addEventListener("pointerup", (event) => end(event, !isGuardedEdge(event)));
  const interrupted = event => {
    if (!pointers.has(event.pointerId)) return;
    if (selection) cancelGesture();
    else end(event, false);
  };
  interactionTarget.addEventListener("pointercancel", interrupted);
  interactionTarget.addEventListener("lostpointercapture", interrupted);
  function cancelGesture() {
    cancelLeft();
    cancelRight();
    for (const pointerId of [...pointers.keys()]) end({ pointerId }, false);
    releaseDrag();
  }
  return cancelGesture;
}

function renderSlider(component, preset) {
  if (!actionAvailable(preset)) return state.bootstrap.server.hide_unsupported ? null : unsupportedCard(component.label, preset?.support?.reason || "Unavailable.");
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
  if (!actionAvailable(preset)) return state.bootstrap.server.hide_unsupported ? null : unsupportedCard(component.label, preset?.support?.reason || "Unavailable.");
  const card = componentCard(component.label || preset.name);
  const min = Number(component.config.min ?? 0);
  const max = Number(component.config.max ?? 100);
  const step = Number(component.config.step ?? 1);
  let value = Number(component.config.value ?? min);
  card.insertAdjacentHTML("beforeend", `<div class="dial-wrap"><div class="dial" role="slider" tabindex="0" aria-valuemin="${min}" aria-valuemax="${max}" aria-valuenow="${value}"><svg viewBox="0 0 180 180" aria-hidden="true"><circle class="dial-track" cx="90" cy="90" r="72"></circle><circle class="dial-value" cx="90" cy="90" r="72"></circle></svg><div class="dial-center"><div><strong>${value}</strong><small>Drag up or down</small></div></div></div></div>`);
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
  if (!canRead && !canWrite && !canUpload && !canDownload) return state.bootstrap.server.hide_unsupported ? null : unsupportedCard(component.label, "Transfer permission required.");
  const card = componentCard(component.label || "Clipboard and files");
  card.insertAdjacentHTML("beforeend", `
    <textarea class="transfer-text" placeholder="Paste here or get text from your PC" aria-label="Clipboard"></textarea>
    ${clipboardCapability.supported ? "" : `<p class="fine-print transfer-warning">${escapeHtml(clipboardCapability.reason || "PC clipboard unavailable.")}</p>`}
    <div class="transfer-actions">
      ${canWrite ? '<button type="button" data-send-clipboard>Send to PC</button>' : ''}
      ${canRead ? '<button type="button" data-read-clipboard>Get from PC</button>' : ''}
      <button type="button" data-copy-local>Copy</button>
      ${canUpload ? '<label class="file-picker-label">Send file<input type="file" multiple></label>' : ''}
      ${canDownload ? '<button type="button" data-refresh-files>PC files</button>' : ''}
    </div>
    <p class="fine-print transfer-status" role="status"></p>
    <p class="fine-print transfer-location">PC folder <code>${escapeHtml(state.bootstrap.server.transfer_directory || "Shared folder")}</code></p>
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
      toast("Copied.", false);
    } catch { toast("Select text and copy it manually.", true); }
  });
  card.querySelector("input[type=file]")?.addEventListener("change", async (event) => {
    const status = card.querySelector(".transfer-status");
    const picker = card.querySelector(".file-picker-label");
    const files = [...event.target.files];
    const maxBytes = Number(state.bootstrap.server.max_upload_mb || 100) * 1024 * 1024;
    picker?.classList.add("busy");
    for (const file of files) {
      if (file.size > maxBytes) {
        const message = `${file.name} exceeds the limit (${state.bootstrap.server.max_upload_mb}  MB).`;
        status.textContent = message;
        addFeedback(message, "error");
        continue;
      }
      status.textContent = `${file.name} · Sending…`;
      try {
        const result = await uploadFile(file);
        status.textContent = `Sent ${result.name} (${formatBytes(result.size)}) · Saved in ${result.saved_to}`;
        addFeedback(`Sent ${result.name}`, "ok");
        toast(`${result.name} sent.`);
      } catch (error) {
        status.textContent = `Send failed ${error.message}`;
        addFeedback(`Send failed ${error.message}`, "error");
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

function setTransferButtonBusy(button, busy, label = "Download") {
  if (!button) return;
  if (!button.dataset.defaultLabel) button.dataset.defaultLabel = button.textContent.trim();
  button.disabled = busy;
  button.classList.toggle("busy", busy);
  button.setAttribute("aria-busy", String(busy));
  button.textContent = busy ? label : button.dataset.defaultLabel;
}

async function refreshFileList(card, triggerButton = null) {
  const list = card.querySelector(".file-list");
  setTransferButtonBusy(triggerButton, true, "Checking files…");
  list.innerHTML = "<p class='fine-print'>Loading…</p>";
  try {
    const payload = await api("/api/mobile/files");
    list.replaceChildren();
    if (!payload.files.length) {
      list.innerHTML = "<p class='fine-print'>No files to download.</p>";
      return;
    }
    for (const file of payload.files) {
      const row = document.createElement("div");
      row.className = "file-row";
      row.innerHTML = `<span>${escapeHtml(file.name)} · ${formatBytes(file.size)}</span><button type="button">Download</button>`;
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
  setTransferButtonBusy(button, true, "Downloading…");
  status.textContent = `${filename} · Downloading…`;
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
    button.textContent = "Saved ✓";
    status.textContent = `Downloaded ${filename}`;
    addFeedback(`Downloaded ${filename}`, "ok");
    mobileHaptics.trigger("success");
  } catch (error) {
    button.classList.add("failed");
    button.textContent = "Failed ×";
    status.textContent = `Download failed ${error.message}`;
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
    return state.bootstrap.server.hide_unsupported ? null : unsupportedCard(component.label, "Joystick permission required.");
  }
  if (pointerOutput && !pointerAvailable) {
    return state.bootstrap.server.hide_unsupported ? null : unsupportedCard(
      component.label,
      state.bootstrap.capabilities.pointer_input?.reason || "Pointer unavailable.",
    );
  }
  const card = componentCard(component.label || "Joystick");
  const description = pointerOutput
    ? "Move the stick to control the pointer."
    : "Send values to your PC or an assigned script.";
  card.insertAdjacentHTML("beforeend", `<div class="joystick-area" aria-label="Two-axis joystick"><div class="joystick-knob"></div></div><p class="fine-print">${description}</p>`);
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
    const reason = !hasPermission("sensor.stream") ? "Sensor permission required." : !window.isSecureContext ? "Motion sensors require HTTPS." : "This browser does not support motion sensors.";
    return state.bootstrap.server.hide_unsupported ? null : unsupportedCard(component.label || "Motion sensors", reason);
  }
  const card = componentCard(component.label || "Motion sensors");
  card.insertAdjacentHTML("beforeend", `<div class="sensor-state"><div><small>α</small><strong data-alpha>—</strong></div><div><small>β</small><strong data-beta>—</strong></div><div><small>γ</small><strong data-gamma>—</strong></div></div><div class="transfer-actions"><button type="button" data-start-sensor>Start sensors</button></div><p class="fine-print">The browser asks for permission once.</p>`);
  const button = card.querySelector("[data-start-sensor]");
  let active = false;
  button.addEventListener("click", async () => {
    if (active) {
      stopSensor(component.id);
      active = false;
      button.textContent = "Start sensors";
      return;
    }
    try {
      await requestSensorPermission();
      startOrientationSensor(component, card);
      active = true;
      button.textContent = "Stop sensors";
    } catch (error) {
      active = false;
      button.textContent = "Start sensors";
      toast(error.message || "Cannot start sensors.", true);
    }
  });
  return card;
}

async function requestSensorPermission() {
  for (const eventClass of [globalThis.DeviceOrientationEvent, globalThis.DeviceMotionEvent]) {
    if (typeof eventClass?.requestPermission === "function") {
      const result = await eventClass.requestPermission();
      if (result !== "granted") throw new Error("Sensor access denied.");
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
  const card = componentCard(component.label || "Activity");
  card.dataset.feedbackComponent = "true";
  card.dataset.maxItems = component.config.max_items || 5;
  renderFeedbackRows(card);
  return card;
}

function renderFeedbackRows(card) {
  let list = card.querySelector(".feedback-list");
  if (!list) { list = document.createElement("div"); list.className = "feedback-list"; card.append(list); }
  list.replaceChildren();
  const items = state.feedback.slice(0, Number(card.dataset.maxItems));
  if (!items.length) {
    list.innerHTML = '<p class="fine-print">Results appear here.</p>';
    return;
  }
  for (const item of items) {
    const row = document.createElement("div");
    row.className = `feedback-row${item.kind === "error" ? " error" : ""}`;
    const quality = { observed: "Confirmed", assumed: "Estimated", best_effort: "Requested", unknown: "Unknown" }[item.quality] || "";
    row.innerHTML = `<span class="status-dot"></span><span>${escapeHtml(item.message)}${quality ? `<small class="quality-label">${quality}</small>` : ""}</span><time>${item.time}</time>`;
    list.append(row);
  }
}

function refreshFeedbackComponents() {
  document.querySelectorAll("[data-feedback-component]").forEach((card) => renderFeedbackRows(card));
  updateTouchpadLayout();
}

function addFeedback(message, kind = "ok", quality = "") {
  state.feedback.unshift({ message, kind, quality, time: new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) });
  state.feedback = state.feedback.slice(0, 20);
  refreshFeedbackComponents();
}

function unsupportedCard(label, reason) {
  const card = componentCard(label || "Unavailable");
  card.classList.add("unsupported-card");
  card.insertAdjacentHTML("beforeend", `<p>${escapeHtml(reason)}</p>`);
  return card;
}

function componentCard(label) {
  const card = document.createElement("section");
  card.className = "component-card";
  card.innerHTML = `<div class="component-heading"><h2>${escapeHtml(label || "Control")}</h2></div>`;
  return card;
}

async function selectProfile(profileId) {
  state.bootstrap.device.active_profile_id = profileId;
  state.activeWorkspaceId = visibleWorkspaces()[0]?.id || null;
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
        if (status) status.textContent = stopping ? "Stopping…" : "Starting…";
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
    toast("Connection paused.", true);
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
      showConnection("Refreshing session", "Checking this device…", { connectionState: "reconnecting" });
      scheduleReconnect(0);
    } else if (event.code === 4403) {
      showConnection("Scan a new code", "Check that this device is enabled on your PC, then scan again.", { forget: true });
    } else if (event.code === 4409) {
      state.sessionToken = null;
      showConnection("Another device is connected", "Connecting when the other device disconnects.", { retry: true, connectionState: "reconnecting" });
      scheduleReconnect();
    } else if (event.code === 4001) {
      showConnection("Connected in another tab", "Use your most recent tab.", { retry: true });
    } else if (event.code === 4000) {
      showConnection("Disconnected", "Tap Reconnect to try again.", { retry: true, forget: true });
    } else {
      showConnection("Connection lost", "Check that both devices are on the same network.", { retry: true, forget: true, connectionState: "reconnecting" });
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
  if (!state.visible || state.reconnectInFlight || state.initializeInFlight) return;
  if (state.codeToken) return initialize();
  // Returning from the camera must not turn the first-use guide into an error.
  if (!state.sessionToken && !state.credentials && !new URLSearchParams(location.search).has("t")) return;
  state.reconnectInFlight = true;
  setConnectionStatus("reconnecting");
  try {
    if (!state.credentials && new URLSearchParams(location.search).has("t")) {
      await initialize();
      return;
    }
    if (!state.sessionToken) {
      const resumed = await resume(null);
      if (!resumed) {
        const error = new Error("No saved connection.");
        error.status = 401;
        throw error;
      }
    } else {
      try {
        applyBootstrap(await api("/api/mobile/bootstrap"));
      } catch (error) {
        if (error.status !== 401) throw error;
        state.sessionToken = null;
        if (!await resume(null)) throw error;
      }
    }
    if (!state.bootstrap) applyBootstrap(await api("/api/mobile/bootstrap"));
    connectWebSocket();
  } catch (error) {
    if (error.status === 401 || error.status === 403) {
      showConnection("Check your device", String(error.message || "Check that this device is enabled on your PC, then scan again."), { retry: true, forget: Boolean(state.credentials) });
    } else if (error.status === 409) {
      showConnection("Another device is connected", "Connecting when the other device disconnects.", { retry: true, connectionState: "reconnecting" });
      scheduleReconnect();
    } else {
      showConnection("Reconnecting to PC", "Waiting for the network. This page will retry automatically.", { retry: true, forget: Boolean(state.credentials), connectionState: "reconnecting" });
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
    const label = button.dataset.defaultLabel || "Record";
    const status = button.querySelector(".tile-recording-status");
    button.classList.toggle("recording-active", recording);
    if (status) status.textContent = recording ? `Recording ${elapsed}` : "";
    button.setAttribute("aria-label", recording ? `${label}, recording ${elapsed}` : label);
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
        if (status) status.textContent = message.source === "desktop" ? "Sync from PC" : "Synced";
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
        if (status && !input._composing && !input._flushTimer) status.textContent = "Synced";
      }
      break;
    }
    case "keyboard_reset": {
      if (message.session_id !== state.activeKeyboardSessionId) break;
      resetKeyboardSession(undefined, { blur: true, notify: false });
      if (message.reason === "conflict") {
        toast("Text changed on both devices. Sync reset.", true);
      } else if (message.reason === "edit_failed") {
        toast("Could not confirm input. Sync reset.", true);
      } else if (message.reason === "invalid_edit") {
        toast("Invalid text change. Sync reset.", true);
      } else if (message.reason === "sync_failed") {
        toast("Could not sync. Keyboard reset.", true);
      } else if (message.reason === "too_large") {
        toast("Text exceeds 20,000 characters. Sync stopped.", true);
      } else {
        toast("Text field changed. Keyboard reset.");
      }
      break;
    }
    case "copy_sent": toast("Copy sent to PC."); break;
    case "clipboard_value": {
      const transfer = document.querySelector(".transfer-text");
      if (transfer) transfer.value = message.text;
      addFeedback("Clipboard received.", "ok");
      break;
    }
    case "error": {
      settleActionRequest(message.request_id, "error");
      if (String(message.request_id || "").startsWith("keyboard_")) {
        resetKeyboardSession(undefined, { blur: true, notify: false });
      }
      toast(message.message || "Action failed.", true);
      addFeedback(message.message || "Action failed.", "error");
      break;
    }
    case "config_changed": api("/api/mobile/bootstrap").then(applyBootstrap).catch((error) => toast(error.message, true)); break;
    case "busy": showConnection("Another device is connected", message.message, { retry: true }); break;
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

const controlIcons = new Map([
  ["camera", "camera"],
  ["playpause", "play"],
  ["speaker.slash", "volume-x"],
  ["speaker.wave.1", "volume-1"],
  ["speaker.wave.3", "volume-2"],
  ["record.circle", "circle-dot"],
  ["lock", "lock-keyhole"],
  ["rectangle.on.rectangle", "copy"],
  ["arrow.left", "arrow-left"],
  ["arrow.right", "arrow-right"],
  ["square.grid.2x2", "grid-2x2"],
  ["hand.point.up.left", "rectangle-horizontal"],
  ["macwindow.on.rectangle", "panels-top-left"],
  ["rectangle.lefthalf.inset.filled", "square-half-fill"],
  ["rectangle.righthalf.inset.filled", "square-half-fill"],
  ["arrow.up.left.and.arrow.down.right", "maximize"],
  ["minus.rectangle", "minus"],
  ["slider.horizontal.3", "sliders-horizontal"],
  ["arrow.left.arrow.right", "arrow-left-right"],
  ["gyroscope", "move-3d"],
  ["dial.medium", "gauge"],
  ["speaker.wave.2", "volume-2"],
  ["keyboard", "keyboard"],
  ["terminal", "terminal"],
  ["app", "grid-2x2"],
]);

function iconMarkup(name = "") {
  if (String(name).startsWith("asset:")) {
    const filename = String(name).slice("asset:".length);
    return `<img src="/user-icons/${encodeURIComponent(filename)}" alt="" loading="lazy">`;
  }
  const filename = controlIcons.get(name);
  return filename ? `<img class="system-symbol" src="/static/icons/${filename}.svg" alt="">` : "•";
}

function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>'"]/g, (char) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", "'": "&#39;", '"': "&quot;" }[char]));
}
function formatBytes(bytes) {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 ** 2) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1024 ** 2).toFixed(1)} MB`;
}

$("#controlsMode").addEventListener("click", () => {
  stopAllSensors();
  showAllControls = !showAllControls;
  state.activeWorkspaceId = "workspace_quick";
  profileDialog.close();
  renderAll();
});
for (const [name, setting] of Object.entries(motionSettings)) {
  $("#" + name).addEventListener("input", event => setMotionSetting(name, event.target.valueAsNumber, true));
  $(setting.reset).addEventListener("click", () => setMotionSetting(name, null, true));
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
document.addEventListener("praxis:pair", (event) => {
  if (state.initializeInFlight || $("#pairOptions").hidden) return;
  state.codeToken = event.detail;
  initialize();
});
if (!publicSite) $("#codeForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  const input = $("#pcCode");
  const error = $("#codeError");
  const button = event.currentTarget.querySelector("button");
  if (button.disabled || state.initializeInFlight) return;
  const digits = input.value.replace(/\s/g, "");
  if (!/^[0-9]{8}$/.test(digits)) {
    input.setAttribute("aria-invalid", "true");
    error.textContent = "Enter all 8 digits from your PC.";
    input.focus();
    return;
  }
  button.disabled = true;
  button.textContent = "Connecting…";
  error.textContent = "";
  try {
    const response = await api("/api/pair-code", {
      method: "POST", headers: { "Content-Type": "text/plain" }, body: digits,
    });
    input.value = "";
    state.codeToken = response.pair_token;
    await initialize();
  } catch (cause) {
    error.textContent = cause.status === 401 ? "Check the digits on your PC and try again."
      : cause.status === 410 ? "Select Show code on your PC to get a new code."
      : "Could not reach Praxis. Check the PC and your connection.";
    input.setAttribute("aria-invalid", "true");
    input.select();
  } finally {
    button.disabled = false;
    button.textContent = "Connect";
  }
});
$("#pcCode").addEventListener("input", (event) => {
  event.target.removeAttribute("aria-invalid");
  $("#codeError").textContent = "";
});
retryButton.addEventListener("click", () => {
  const hasPairToken = new URLSearchParams(location.search).has("t");
  if (!state.credentials && hasPairToken) initialize();
  else reconnect();
});
forgetButton.addEventListener("click", () => {
  if (!confirm("Forget this PC? You will need a new QR code to connect again.")) return;
  clearCredentials();
  location.href = "/mobile";
});

document.addEventListener("visibilitychange", () => {
  state.visible = !document.hidden;
  if (publicSite) return;
  if (!state.visible) {
    resetKeyboardSession(undefined, { blur: true });
    send({ type: "client_suspend" });
    state.ws?.close(1000, "suspend");
    stopAllSensors();
  } else reconnect();
});
addEventListener("pagehide", () => {
  if (publicSite) return;
  resetKeyboardSession(undefined, { blur: true });
  send({ type: "client_suspend" });
  state.ws?.close(1000, "pagehide");
});

if (!publicSite) {
  globalThis.PraxisMail?.start(() => state.ws?.readyState === WebSocket.OPEN ? state.sessionToken : null);
  initialize();
}

// Keep the authenticated origin stable; Tailscale handles changes of physical route.
// Never send stored credentials to other discovered IP addresses.
function recoverAfterNetworkChange() {
  if (!state.visible) return;
  resetKeyboardSession(undefined, { blur: true });
  stopAllSensors();
  state.ws?.close(1000, "network changed");
  scheduleReconnect(0);
}
if (!publicSite) {
  addEventListener("online", recoverAfterNetworkChange);
  navigator.connection?.addEventListener?.("change", recoverAfterNetworkChange);
}

$("#displayButton")?.addEventListener("click", () => { profileDialog.close(); window.PraxisDisplay.open(api); });
