const state = {
  payload: null,
  savedConfig: null,
  dirty: false,
  editingActionId: null,
  editingComponent: null,
  simpleCallback: null,
  pollTimer: null,
  qrRefreshTimer: null,
  qrExpiresAt: 0,
  qrGenerating: false,
  qrRefreshPending: false,
  pairingAdvertiseHost: null,
  lifecycleRequested: null,
};

const $ = (selector) => document.querySelector(selector);
const $$ = (selector) => [...document.querySelectorAll(selector)];
const adminToken = document.querySelector('meta[name="praxis-admin-token"]')?.content || "";

const permissionLabels = {
  "action.execute": "登録済みアクションを実行",
  "input.pointer": "マウス／トラックパッド入力",
  "input.keyboard": "キーボード入力",
  "clipboard.read": "PCクリップボードを読む",
  "clipboard.write": "PCクリップボードへ書く",
  "file.upload": "端末からPCへファイル送信",
  "file.download": "PCから端末へファイル取得",
  "sensor.stream": "端末センサーを送信",
  "joystick.stream": "ジョイスティックを送信",
};

const componentLabels = {
  button: "ボタン",
  touchpad: "トラックパッド",
  keyboard: "キーボード",
  slider: "スライダー",
  dial: "ダイヤル",
  transfer: "クリップボード／ファイル",
  joystick: "ジョイスティック",
  sensor: "端末センサー",
  feedback: "フィードバック",
};

const componentParameterHelp = {
  action_preset_id: "この部品を操作したときに実行する、PC側の登録済みアクションを選びます。",
  "button.interaction": "タップは短く押して実行、トグルは状態を切り替える操作、長押しは指定時間押し続けたときだけ実行します。",
  "button.hold_ms": "長押し操作が成立するまでの時間です。短いほど素早く、長いほど誤操作しにくくなります。",
  "slider.min": "スライダーが送信できる最小値です。音量では通常0を指定します。",
  "slider.max": "スライダーが送信できる最大値です。音量では通常100を指定します。",
  "slider.step": "スライダーを1段動かしたときに変化する値です。",
  "slider.value": "PCの状態をまだ取得できていないときに最初に表示する値です。",
  "dial.min": "ダイヤルが送信できる最小値です。音量では通常0を指定します。",
  "dial.max": "ダイヤルが送信できる最大値です。音量では通常100を指定します。",
  "dial.step": "ダイヤル操作1段あたりの値の変化量です。",
  "dial.value": "PCの状態をまだ取得できていないときに最初に表示する値です。",
  haptic_frequency_hz: "連続操作中に1秒あたり何回まで振動させるかを制限します。0にすると振動しません。",
  haptic_step: "値がここで指定した幅だけ変化したときに振動します。大きくすると振動回数が減ります。",
  "touchpad.sensitivity": "指の移動量に対するマウスポインターの基本移動倍率です。",
  "touchpad.acceleration": "指を速く動かしたときに追加する加速の強さです。0に近いほど一定速度になります。",
  "touchpad.scroll_sensitivity": "2本指スクロールの移動倍率です。",
  "touchpad.hold_to_drag_ms": "1本指を動かさずに押し続け、ドラッグ状態へ切り替わるまでの時間です。",
  "touchpad.interpolation_ms": "通信の合間を小さな移動に分けて補い、ポインターを滑らかにする時間です。大きすぎると遅延感が増えます。",
  "touchpad.inertia_delay_ms": "入力が途切れたと判断するまで待つ時間です。短いほど早く補間へ移りますが、細かな停止にも反応します。",
  "touchpad.inertia_ms": "一時的に通信が途切れたとき、直前の速度から移動を補う最大時間です。0で無効になります。",
  "touchpad.rotation_degrees": "スマートフォンの持ち方に合わせて、指の移動方向とPCポインターの方向を回転します。",
  "touchpad.tap_to_click": "1本指の短いタップをPCの左クリックとして送信します。",
  "touchpad.two_finger_tap_right_click": "2本指の短いタップをPCの右クリックとして送信します。",
  "keyboard.placeholder": "スマートフォンのキーボード入力欄が空のときに表示する案内文です。",
  "joystick.output": "ジョイスティック値で直接ポインターを動かすか、値を登録済みスクリプトへ送るかを選びます。",
  "joystick.deadzone": "中央付近で入力を0として扱う範囲です。大きくすると指を離した際の微小な揺れを抑えます。",
  "joystick.rate_hz": "ジョイスティックの値を1秒あたり何回PCへ送るかを指定します。",
  "joystick.spring_return": "指を離したときに表示と送信値を自動で中央へ戻します。",
  "joystick.pointer_speed": "ジョイスティックを最大まで倒したときのポインター移動速度です。",
  "joystick.pointer_curve": "中央付近を細かく、外側を速くする加速カーブです。1で直線的に変化します。",
  "sensor.rate_hz": "端末の傾きなどのセンサー値を1秒あたり何回PCへ送るかを指定します。",
  "feedback.max_items": "スマートフォンのフィードバック欄に残す直近の操作結果件数です。",
};

const networkKindLabels = {
  stable: "mDNS",
  usb: "USB",
  wifi: "Wi‑Fi",
  ethernet: "Ethernet",
  tailscale: "Tailscale",
  vpn: "VPN",
  virtual: "仮想",
  network: "Network",
};

const localScriptActionPrefix = "praxis-create-script-action:";

const builtInIcons = [
  ["", "自動／なし"], ["camera", "カメラ"], ["playpause", "再生"],
  ["speaker.slash", "ミュート"], ["speaker.wave.1", "音量 −"],
  ["speaker.wave.2", "音量"], ["speaker.wave.3", "音量 ＋"], ["record.circle", "録画"],
  ["lock", "ロック"], ["rectangle.on.rectangle", "アプリ"], ["arrow.left", "左"],
  ["arrow.right", "右"], ["hand.point.up.left", "ポインター"],
  ["slider.horizontal.3", "コントロール"], ["arrow.left.arrow.right", "受け渡し"],
  ["gyroscope", "センサー"], ["dial.medium", "ダイヤル"], ["keyboard", "キーボード"],
  ["terminal", "ターミナル"],
];

const iconGlyphs = {
  camera: "◎", playpause: "▶︎", "speaker.slash": "◖", "speaker.wave.1": "−",
  "speaker.wave.2": "◕", "speaker.wave.3": "+", "record.circle": "●", lock: "▣",
  "rectangle.on.rectangle": "▱", "arrow.left": "←", "arrow.right": "→",
  "hand.point.up.left": "⌁", "slider.horizontal.3": "≡", "arrow.left.arrow.right": "↔",
  gyroscope: "◉", "dial.medium": "◌", keyboard: "⌨",
  terminal: "›_",
};

function uid(prefix) {
  if (crypto.randomUUID) return `${prefix}_${crypto.randomUUID().replaceAll("-", "").slice(0, 12)}`;
  return `${prefix}_${Date.now().toString(16)}${Math.random().toString(16).slice(2, 8)}`;
}

async function api(path, options = {}) {
  const headers = new Headers(options.headers || {});
  headers.set("X-Praxis-Admin-Token", adminToken);
  if (options.body && !(options.body instanceof FormData)) headers.set("Content-Type", "application/json");
  const response = await fetch(path, { ...options, headers });
  if (!response.ok) {
    let message = `HTTP ${response.status}`;
    try { const body = await response.json(); message = body.detail || body.message || message; } catch {}
    throw new Error(typeof message === "string" ? message : JSON.stringify(message));
  }
  return response.json();
}

async function load({ quiet = false } = {}) {
  try {
    const payload = await api("/api/admin/state");
    if (!state.dirty || !state.payload) {
      state.payload = payload;
      state.savedConfig = structuredClone(payload.config);
    }
    else {
      state.payload.server = payload.server;
      state.payload.capabilities = payload.capabilities;
      state.payload.network_addresses = payload.network_addresses;
    }
    render();
    return true;
  } catch (error) {
    if (!quiet) toast(error.message, true);
    return false;
  }
}

function render() {
  if (!state.payload) return;
  renderConnection();
  renderDevices();
  renderProfiles();
  renderActions();
  renderSettings();
  renderCapabilities();
  updateSaveUI();
}

function markDirty() {
  state.dirty = true;
  updateSaveUI();
}

function updateSaveUI() {
  $("#saveButton").disabled = !state.dirty;
  $("#revertButton").disabled = !state.dirty;
  $("#saveState").textContent = state.dirty ? "未保存の変更" : "保存済み";
  $("#saveState").classList.toggle("dirty", state.dirty);
}

async function save() {
  try {
    const config = structuredClone(state.payload.config);
    for (const preset of config.action_presets) delete preset.support;
    const result = await api("/api/admin/config", { method: "PUT", body: JSON.stringify({ config }) });
    state.payload = result;
    state.savedConfig = structuredClone(result.config);
    state.dirty = false;
    render();
    toast("設定を保存しました。");
    return true;
  } catch (error) {
    toast(`保存できません: ${error.message}`, true);
    return false;
  }
}

function revertChanges() {
  if (!state.dirty || !state.savedConfig) return;
  if (!confirm("保存前の変更をすべて、直前に保存した状態へ戻しますか？")) return;
  state.payload.config = structuredClone(state.savedConfig);
  state.dirty = false;
  render();
  toast("未保存の変更をもとに戻しました。");
}

function renderConnection() {
  const { server, config } = state.payload;
  $("#adminUrl").textContent = `${location.origin}/admin`;
  $("#dataDir").textContent = server.data_dir;
  $("#inputBackend").textContent = server.input_backend;
  $("#mdnsState").textContent = server.mdns?.supported ? `${server.mdns.hostname}（利用可能）` : `${server.mdns?.hostname || "—"}（${server.mdns?.reason || "利用不可"}）`;
  $("#pairingMode").textContent = "LAN / Tailscale直接接続";
  const active = config.devices.find((item) => item.id === server.active_device_id);
  $("#activeDevice").textContent = active?.name || "なし";
  $("#activeBadge").textContent = active ? "接続中" : "未接続";
  $("#activeBadge").classList.toggle("connected", Boolean(active));
  $("#disconnectButton").disabled = !active;
  $("#hapticTestButton").disabled = !active;
  if (state.qrExpiresAt && !server.pairing_token_expires_at && !state.qrGenerating) {
    queueMicrotask(() => generateQr({ quiet: true }));
  }
  const connection = server.active_connection;
  if (connection) {
    const routeKind = networkKindLabels[connection.kind] || connection.kind || "Network";
    const routeAddress = connection.local_address || connection.requested_host || "不明";
    const routeInterface = connection.interface ? ` · ${connection.interface}` : "";
    const replyKind = networkKindLabels[connection.reply_kind] || connection.reply_kind || "Network";
    const replyRoute = connection.reply_interface && connection.reply_interface !== connection.interface
      ? ` → OS返信 ${replyKind} · ${connection.reply_interface}`
      : "";
    $("#activeRoute").textContent = `${routeKind}${routeInterface} · ${routeAddress}${replyRoute}`;
    $("#activeClient").textContent = connection.client_address || "不明";
  } else {
    $("#activeRoute").textContent = "未接続";
    $("#activeClient").textContent = "未接続";
  }

  renderNetworkRoutes();
}

function renderNetworkRoutes() {
  const container = $("#networkRouteList");
  const warning = $("#networkRouteWarning");
  container.replaceChildren();
  const addresses = (state.payload?.network_addresses || [])
    .filter((item) => item.pairing_eligible !== false);
  if (!addresses.length) {
    const empty = document.createElement("p");
    empty.className = "network-route-empty";
    empty.textContent = "利用可能なIPv4経路が見つかりません。ネットワーク接続を確認して再検出してください。";
    container.append(empty);
    warning.hidden = true;
    return;
  }
  if (state.pairingAdvertiseHost && !addresses.some((item) => item.address === state.pairingAdvertiseHost)) {
    state.pairingAdvertiseHost = null;
  }
  const selectedAddress = state.pairingAdvertiseHost
    || state.payload.server.preferred_advertise_host
    || addresses[0].address;
  for (const item of addresses) {
    const route = document.createElement("button");
    route.type = "button";
    route.className = "network-route";
    route.classList.toggle("selected", item.address === selectedAddress);
    route.classList.toggle("route-conflict", (item.conflicting_interfaces || []).length > 1);
    route.classList.toggle("route-preferred", Boolean(item.route_preferred));
    const kind = document.createElement("span");
    kind.className = "network-route-kind";
    kind.textContent = networkKindLabels[item.kind] || item.kind;
    const detail = document.createElement("span");
    detail.className = "network-route-detail";
    const address = document.createElement("strong");
    address.textContent = item.prefix_length == null ? item.address : `${item.address}/${item.prefix_length}`;
    const name = document.createElement("small");
    const metric = item.route_metric == null ? "" : ` · metric ${item.route_metric}`;
    const selected = item.address === selectedAddress ? " · 選択中" : "";
    name.textContent = `${item.interface}${metric}${selected}`;
    detail.append(address, name);
    route.append(kind, detail);
    route.addEventListener("click", () => {
      if (state.pairingAdvertiseHost === item.address) return;
      state.pairingAdvertiseHost = item.address;
      renderNetworkRoutes();
      generateQr();
    });
    container.append(route);
  }
  const selected = addresses.find((item) => item.address === selectedAddress);
  const selectedKind = networkKindLabels[selected?.kind] || selected?.kind || "ネットワーク";
  $("#pairingMode").textContent = `${selectedKind}直接接続 · ${selected?.interface || "自動選択"}`;
  const conflicts = selected?.conflicting_interfaces || [];
  if (selected?.kind === "tailscale") {
    warning.hidden = false;
    warning.textContent = "スマートフォンでもTailscaleを接続し、PCと同じtailnetに参加してからQRを読み取ってください。";
  } else if (conflicts.length > 1) {
    warning.hidden = false;
    if (selected.route_preferred) {
      warning.textContent = `同じネットワークに ${conflicts.join(" / ")} があります。この経路は現在のOS優先経路ですが、安定性のため不要な側を切断してください。`;
    } else {
      const preferredRoute = addresses.find((item) => item.network === selected.network && item.route_preferred);
      const preferredName = preferredRoute?.kind === "ethernet" ? "Ethernet" : preferredRoute?.interface;
      warning.textContent = `経路が競合しています。${selected.interface}を選んでも、OSの返信は${preferredRoute?.interface || "別のインターフェース"}を通る可能性があります。安定させるには${preferredRoute ? `${preferredName}を選ぶか、` : ""}使わない側を切断してください。`;
    }
  } else {
    warning.hidden = true;
    warning.textContent = "";
  }
}

function scheduleQrRefresh(expiresAt, retryDelay = null) {
  clearTimeout(state.qrRefreshTimer);
  const expiry = Date.parse(expiresAt || "");
  state.qrExpiresAt = Number.isFinite(expiry) ? expiry : 0;
  const delay = retryDelay ?? Math.max(1000, state.qrExpiresAt - Date.now());
  state.qrRefreshTimer = setTimeout(async () => {
    state.qrRefreshTimer = null;
    const refreshed = await load({ quiet: true });
    if (!refreshed) {
      scheduleQrRefresh(null, 10000);
      return;
    }
    const serverExpiry = Date.parse(state.payload.server.pairing_token_expires_at || "");
    if (Number.isFinite(serverExpiry) && serverExpiry > Date.now()) {
      scheduleQrRefresh(state.payload.server.pairing_token_expires_at);
    } else if (!state.qrGenerating) {
      generateQr({ quiet: true });
    }
  }, delay);
}

async function generateQr({ quiet = false } = {}) {
  if (!state.payload) return;
  if (state.qrGenerating) {
    state.qrRefreshPending = true;
    return;
  }
  state.qrGenerating = true;
  if ($("#qrImage").hidden) $("#qrPlaceholder").textContent = "QRコードを準備しています…";
  try {
    const advertiseHost = state.pairingAdvertiseHost
      || state.payload.server.preferred_advertise_host;
    const payload = await api("/api/admin/pairing", {
      method: "POST",
      body: JSON.stringify({ advertise_host: advertiseHost }),
    });
    $("#qrImage").src = payload.qr_data_url;
    $("#qrImage").hidden = false;
    $("#qrPlaceholder").hidden = true;
    $("#pairUrl").textContent = payload.url;
    $("#qrExpiry").textContent = `次回更新: ${new Date(payload.expires_at).toLocaleString()}（直前のQRも更新後10分間有効）`;
    scheduleQrRefresh(payload.expires_at);
  } catch (error) {
    if ($("#qrImage").hidden) $("#qrPlaceholder").textContent = "QRコードを準備できませんでした";
    $("#qrExpiry").textContent = "10秒後に自動で再試行します。";
    scheduleQrRefresh(null, 10000);
    if (!quiet) toast(error.message, true);
  } finally {
    state.qrGenerating = false;
    if (state.qrRefreshPending) {
      state.qrRefreshPending = false;
      queueMicrotask(() => generateQr({ quiet: true }));
    }
  }
}

function renderDevices() {
  const container = $("#deviceList");
  container.replaceChildren();
  const devices = state.payload.config.devices;
  if (!devices.length) {
    container.innerHTML = '<article class="panel"><p>登録済み端末はありません。接続画面でQRコードを生成してください。</p></article>';
    return;
  }
  for (const device of devices) {
    const card = document.createElement("article");
    card.className = "item-card";
    card.innerHTML = `
      <div class="item-card-header">
        <div class="item-card-title"><h3>${escapeHtml(device.name)}</h3><p>${escapeHtml(device.platform)} · 最終確認 ${formatDate(device.last_seen_at)}</p></div>
        <div class="item-actions">
          <button class="mini-button" data-rename>名前変更</button>
          <button class="mini-button destructive" data-delete>登録解除</button>
        </div>
      </div>
      <label class="switch-row"><span><strong>この端末を有効にする</strong><small>オフにすると再接続と操作を拒否します。</small></span><input type="checkbox" role="switch" data-enabled ${device.enabled ? "checked" : ""}></label>
      <div class="permission-grid"></div>
      <div class="profile-block">
        <div class="profile-header"><strong>利用できるプロファイル</strong><label><span>起動時</span><select class="field-control" data-active-profile></select></label></div>
        <div class="permission-grid" data-profile-permissions></div>
      </div>`;
    card.querySelector("[data-rename]").addEventListener("click", () => simpleNameDialog("端末名を変更", device.name, (name) => { device.name = name; markDirty(); renderDevices(); }));
    card.querySelector("[data-delete]").addEventListener("click", () => {
      if (!confirm(`${device.name}の登録を解除しますか？`)) return;
      state.payload.config.devices = state.payload.config.devices.filter((item) => item.id !== device.id);
      markDirty(); renderDevices();
    });
    card.querySelector("[data-enabled]").addEventListener("change", (event) => { device.enabled = event.target.checked; markDirty(); });

    const permissionGrid = card.querySelector(".permission-grid");
    for (const permission of Object.keys(permissionLabels)) {
      const label = document.createElement("label");
      label.className = "check-row";
      label.innerHTML = `<input type="checkbox" ${device.permissions.includes(permission) ? "checked" : ""}><span>${permissionLabels[permission]}</span>`;
      label.querySelector("input").addEventListener("change", (event) => {
        if (event.target.checked && !device.permissions.includes(permission)) device.permissions.push(permission);
        if (!event.target.checked) device.permissions = device.permissions.filter((item) => item !== permission);
        markDirty();
      });
      permissionGrid.append(label);
    }

    const activeSelect = card.querySelector("[data-active-profile]");
    activeSelect.append(new Option("未選択", ""));
    for (const profile of state.payload.config.profiles.filter((item) => device.allowed_profile_ids.includes(item.id))) {
      activeSelect.append(new Option(profile.name, profile.id));
    }
    activeSelect.value = device.active_profile_id || "";
    activeSelect.addEventListener("change", (event) => { device.active_profile_id = event.target.value || null; markDirty(); });

    const profileGrid = card.querySelector("[data-profile-permissions]");
    for (const profile of state.payload.config.profiles) {
      const label = document.createElement("label");
      label.className = "check-row";
      label.innerHTML = `<input type="checkbox" ${device.allowed_profile_ids.includes(profile.id) ? "checked" : ""}><span>${escapeHtml(profile.name)}</span>`;
      label.querySelector("input").addEventListener("change", (event) => {
        if (event.target.checked && !device.allowed_profile_ids.includes(profile.id)) device.allowed_profile_ids.push(profile.id);
        if (!event.target.checked) {
          device.allowed_profile_ids = device.allowed_profile_ids.filter((item) => item !== profile.id);
          if (device.active_profile_id === profile.id) device.active_profile_id = device.allowed_profile_ids[0] || null;
        }
        markDirty(); renderDevices();
      });
      profileGrid.append(label);
    }
    container.append(card);
  }
}

function renderProfiles() {
  const container = $("#profileEditor");
  container.replaceChildren();
  for (const profile of state.payload.config.profiles) {
    const card = document.createElement("article");
    card.className = "item-card";
    card.innerHTML = `
      <div class="item-card-header">
        <div class="item-card-title"><h3>${escapeHtml(profile.name)}</h3><p>${profile.workspaces.length}ワークスペース · 自動切り替えなし</p></div>
        <div class="item-actions"><button class="mini-button" data-add-workspace>ワークスペース追加</button><button class="mini-button" data-rename>名前変更</button><button class="mini-button destructive" data-delete>削除</button></div>
      </div><div class="workspace-list"></div>`;
    card.querySelector("[data-add-workspace]").addEventListener("click", () => simpleNameDialog("ワークスペースを追加", "新しいワークスペース", (name) => {
      profile.workspaces.push({ id: uid("workspace"), name, icon: "circle.grid.2x2", components: [] }); markDirty(); renderProfiles();
    }));
    card.querySelector("[data-rename]").addEventListener("click", () => simpleNameDialog("プロファイル名を変更", profile.name, (name) => { profile.name = name; markDirty(); renderProfiles(); }));
    card.querySelector("[data-delete]").addEventListener("click", () => deleteProfile(profile));
    const workspaceList = card.querySelector(".workspace-list");
    for (const workspace of profile.workspaces) workspaceList.append(renderWorkspaceCard(profile, workspace));
    container.append(card);
  }
}

function renderWorkspaceCard(profile, workspace) {
  const card = document.createElement("section");
  card.className = "workspace-card";
  card.innerHTML = `
    <div class="workspace-header">
      <div><strong>${escapeHtml(workspace.name)}</strong><span class="meta-chip">${workspace.components.length}部品</span></div>
      <div class="item-actions"><button class="mini-button" data-add>部品追加</button><button class="mini-button" data-rename>名前変更</button><button class="mini-button destructive" data-delete>削除</button></div>
    </div><div class="workspace-designer"><div class="phone-preview" aria-label="${escapeHtml(workspace.name)}のスマホ模擬画面"><div class="phone-sensor"></div><div class="phone-preview-header"><small>Praxis</small><strong>${escapeHtml(workspace.name)}</strong></div><div class="phone-preview-grid"></div><div class="phone-preview-tabs"><span></span><span class="active"></span><span></span></div></div><div class="component-list"></div></div>`;
  card.querySelector("[data-add]").addEventListener("click", () => openComponentDialog(profile.id, workspace.id));
  card.querySelector("[data-rename]").addEventListener("click", () => simpleNameDialog("ワークスペース名を変更", workspace.name, (name) => { workspace.name = name; markDirty(); renderProfiles(); }));
  card.querySelector("[data-delete]").addEventListener("click", () => {
    if (!confirm(`${workspace.name}を削除しますか？`)) return;
    profile.workspaces = profile.workspaces.filter((item) => item.id !== workspace.id);
    markDirty(); renderProfiles();
  });
  const list = card.querySelector(".component-list");
  const preview = card.querySelector(".phone-preview-grid");
  preview.addEventListener("dragover", (event) => event.preventDefault());
  preview.addEventListener("drop", (event) => {
    event.preventDefault();
    moveDroppedComponent(event, profile.id, workspace.id, workspace.components.length);
  });
  workspace.components.forEach((component, index) => {
    preview.append(renderPhonePreviewTile(profile, workspace, component, index));
    const row = document.createElement("div");
    row.className = "component-row";
    const preset = state.payload.config.action_presets.find((item) => item.id === component.config.action_preset_id);
    row.innerHTML = `<div class="component-glyph">${component.type.slice(0, 2).toUpperCase()}</div><div><strong>${escapeHtml(component.label || componentLabels[component.type])}</strong><small>${componentLabels[component.type]}${preset ? ` · ${escapeHtml(preset.name)}` : ""}</small></div><div class="item-actions"><button class="mini-button" data-up aria-label="上へ">↑</button><button class="mini-button" data-down aria-label="下へ">↓</button><button class="mini-button" data-edit>編集</button><button class="mini-button destructive" data-delete>削除</button></div>`;
    row.querySelector("[data-up]").disabled = index === 0;
    row.querySelector("[data-down]").disabled = index === workspace.components.length - 1;
    row.querySelector("[data-up]").addEventListener("click", () => moveItem(workspace.components, index, index - 1));
    row.querySelector("[data-down]").addEventListener("click", () => moveItem(workspace.components, index, index + 1));
    row.querySelector("[data-edit]").addEventListener("click", () => openComponentDialog(profile.id, workspace.id, component.id));
    row.querySelector("[data-delete]").addEventListener("click", () => { workspace.components.splice(index, 1); markDirty(); renderProfiles(); });
    list.append(row);
  });
  const addTile = document.createElement("button");
  addTile.type = "button";
  addTile.className = "phone-add-tile";
  addTile.innerHTML = '<span>＋</span><small>部品を追加</small>';
  addTile.addEventListener("click", () => openComponentDialog(profile.id, workspace.id));
  preview.append(addTile);
  return card;
}

function renderPhonePreviewTile(profile, workspace, component, index) {
  const tile = document.createElement("button");
  tile.type = "button";
  tile.draggable = true;
  tile.className = `phone-component phone-size-${component.size || "medium"} phone-type-${component.type}`;
  tile.innerHTML = `<span class="phone-component-icon">${adminIconMarkup(component.icon, component.type)}</span><strong>${escapeHtml(component.label || componentLabels[component.type])}</strong>`;
  tile.addEventListener("click", () => openComponentDialog(profile.id, workspace.id, component.id));
  tile.addEventListener("dragstart", (event) => {
    tile.classList.add("dragging");
    event.dataTransfer.effectAllowed = "move";
    event.dataTransfer.setData("application/x-praxis-component", JSON.stringify({
      profileId: profile.id,
      workspaceId: workspace.id,
      componentId: component.id,
    }));
  });
  tile.addEventListener("dragend", () => tile.classList.remove("dragging"));
  tile.addEventListener("dragover", (event) => {
    event.preventDefault();
    event.stopPropagation();
    event.dataTransfer.dropEffect = "move";
    tile.classList.add("drop-target");
  });
  tile.addEventListener("dragleave", () => tile.classList.remove("drop-target"));
  tile.addEventListener("drop", (event) => {
    event.preventDefault();
    event.stopPropagation();
    moveDroppedComponent(event, profile.id, workspace.id, index);
  });
  return tile;
}

function moveDroppedComponent(event, targetProfileId, targetWorkspaceId, targetIndex) {
  let payload;
  try {
    payload = JSON.parse(event.dataTransfer.getData("application/x-praxis-component"));
  } catch {
    return;
  }
  const source = findWorkspace(payload.profileId, payload.workspaceId);
  const target = findWorkspace(targetProfileId, targetWorkspaceId);
  if (!source || !target) return;
  const sourceIndex = source.components.findIndex((item) => item.id === payload.componentId);
  if (sourceIndex < 0) return;
  const [component] = source.components.splice(sourceIndex, 1);
  let insertionIndex = targetIndex;
  if (source === target && sourceIndex < targetIndex) insertionIndex -= 1;
  target.components.splice(Math.max(0, Math.min(insertionIndex, target.components.length)), 0, component);
  markDirty();
  renderProfiles();
}

function moveItem(items, from, to) {
  if (to < 0 || to >= items.length) return;
  const [item] = items.splice(from, 1); items.splice(to, 0, item); markDirty(); renderProfiles();
}

function deleteProfile(profile) {
  if (!confirm(`${profile.name}を削除しますか？`)) return;
  state.payload.config.profiles = state.payload.config.profiles.filter((item) => item.id !== profile.id);
  for (const device of state.payload.config.devices) {
    device.allowed_profile_ids = device.allowed_profile_ids.filter((item) => item !== profile.id);
    if (device.active_profile_id === profile.id) device.active_profile_id = device.allowed_profile_ids[0] || null;
  }
  markDirty(); renderProfiles(); renderDevices();
}

function renderActions() {
  const container = $("#actionList");
  container.replaceChildren();
  for (const preset of state.payload.config.action_presets) {
    const catalog = state.payload.catalog.find((item) => item.type === preset.action_type);
    const card = document.createElement("article");
    card.className = "item-card";
    const support = preset.support || { supported: true };
    card.innerHTML = `
      <div class="item-card-header">
        <div class="item-card-title"><h3>${escapeHtml(preset.name)}</h3><p>${escapeHtml(catalog?.name || preset.action_type)}</p><div class="action-meta"><span class="meta-chip">${escapeHtml(preset.action_type)}</span><span class="meta-chip">${support.supported ? "利用可能" : "利用不可"}</span>${preset.privileged ? '<span class="meta-chip">管理者権限候補</span>' : ""}</div></div>
        <div class="item-actions"><button class="mini-button" data-test ${support.supported ? "" : "disabled"}>テスト</button><button class="mini-button" data-edit>編集</button><button class="mini-button destructive" data-delete>削除</button></div>
      </div>${support.reason ? `<p class="fine-print">${escapeHtml(support.reason)}</p>` : ""}`;
    card.querySelector("[data-test]").addEventListener("click", () => testAction(preset, catalog));
    card.querySelector("[data-edit]").addEventListener("click", () => openActionDialog(preset.id));
    card.querySelector("[data-delete]").addEventListener("click", () => deleteAction(preset));
    container.append(card);
  }
}

async function testAction(preset, catalog) {
  if (catalog?.dangerous && !confirm(`${preset.name}を実行します。続行しますか？`)) return;
  try {
    const result = await api(`/api/admin/test-action/${encodeURIComponent(preset.id)}`, { method: "POST" });
    toast(result.message, result.status !== "ok");
  } catch (error) { toast(error.message, true); }
}

function deleteAction(preset) {
  const refs = [];
  for (const profile of state.payload.config.profiles) for (const workspace of profile.workspaces) for (const component of workspace.components) if (component.config.action_preset_id === preset.id) refs.push(`${profile.name} / ${workspace.name} / ${component.label}`);
  if (refs.length) { toast(`先に割り当てを解除してください: ${refs.slice(0, 3).join("、")}`, true); return; }
  if (!confirm(`${preset.name}を削除しますか？`)) return;
  state.payload.config.action_presets = state.payload.config.action_presets.filter((item) => item.id !== preset.id);
  markDirty(); renderActions();
}

function renderSettings() {
  const settings = state.payload.config.server;
  setValueUnlessFocused("#displayNameInput", settings.display_name);
  setValueUnlessFocused("#localHostnameInput", settings.local_hostname);
  setValueUnlessFocused("#transferDirInput", settings.transfer_directory);
  $("#resolvedTransferDir").textContent = state.payload.server.transfer_directory;
  const pathSupport = state.payload.capabilities.path_open;
  $("#openShareFolderButton").disabled = !pathSupport?.supported;
  $("#openShareFolderButton").title = pathSupport?.reason || "";
  setValueUnlessFocused("#maxUploadInput", settings.max_upload_mb);
  $("#hideUnsupportedInput").checked = settings.hide_unsupported_mobile_components;
  $("#allowPrivilegedInput").checked = settings.allow_privileged_scripts;
  $("#runtimeVersion").textContent = state.payload.server.version || "—";
  $("#runtimeBuild").textContent = state.payload.server.build_id || "—";
  const lifecycleAvailable = Boolean(state.payload.server.lifecycle_available);
  const lifecycleBusy = Boolean(state.lifecycleRequested || state.payload.server.lifecycle_action);
  $("#restartButton").disabled = !lifecycleAvailable || lifecycleBusy;
  $("#shutdownButton").disabled = !lifecycleAvailable || lifecycleBusy;
  $("#quickShutdownButton").disabled = !lifecycleAvailable || lifecycleBusy;
  $("#lifecycleAvailability").textContent = lifecycleAvailable
    ? "再起動すると、現在の起動引数を保ったままディスク上の最新コードを読み込み直します。"
    : "この起動方法では画面から終了・再起動できません。起動した端末で Ctrl+C を押してください。";
}

function renderCapabilities() {
  const container = $("#capabilityList");
  container.replaceChildren();
  for (const [name, capability] of Object.entries(state.payload.capabilities)) {
    const card = document.createElement("article");
    card.className = "capability-card";
    card.innerHTML = `<header><strong>${escapeHtml(name)}</strong><span class="support-dot ${capability.supported ? "yes" : ""}" title="${capability.supported ? "利用可能" : "利用不可"}"></span></header><p>${escapeHtml(capability.reason || (capability.supported ? "利用できます。" : "利用できません。"))}</p><span class="meta-chip">${escapeHtml(capability.quality || "unknown")}</span>`;
    container.append(card);
  }
}

function openActionDialog(actionId = null) {
  state.editingActionId = actionId;
  const preset = actionId ? state.payload.config.action_presets.find((item) => item.id === actionId) : null;
  $("#actionDialogTitle").textContent = preset ? "アクションを編集" : "アクションを追加";
  $("#actionName").value = preset?.name || "";
  const typeSelect = $("#actionType");
  typeSelect.replaceChildren();
  for (const item of state.payload.catalog) typeSelect.append(new Option(item.name, item.type));
  typeSelect.value = preset?.action_type || state.payload.catalog[0]?.type || "";
  $("#actionEnabled").checked = preset?.enabled ?? true;
  $("#actionPrivileged").checked = preset?.privileged ?? false;
  renderActionFields(preset?.config || {});
  $("#actionDialog").showModal();
}

function renderActionFields(config = {}) {
  const catalog = state.payload.catalog.find((item) => item.type === $("#actionType").value);
  const container = $("#actionDynamicFields");
  container.replaceChildren();
  for (const field of catalog?.fields || []) container.append(fieldControl(field, config[field.key] ?? field.default));
}

function fieldControl(field, value) {
  const label = document.createElement("label");
  label.dataset.key = field.key;
  label.dataset.kind = field.kind;
  const heading = document.createElement("span");
  heading.className = "field-label-row";
  const title = document.createElement("span");
  title.className = "field-label-text";
  title.textContent = field.label;
  heading.append(title);
  if (field.help) heading.append(parameterHelp(field.help));
  label.append(heading);
  let control;
  if (field.kind === "action") {
    return actionPresetPicker(label, field, value);
  } else if (field.kind === "application") {
    control = document.createElement("select");
    control.append(new Option("手動でコマンドを入力", ""));
    for (const application of state.payload.applications || []) {
      control.append(new Option(application.name, application.id));
    }
    control.value = value ?? "";
  } else if (field.kind === "script") {
    control = document.createElement("select");
    control.append(new Option("手動でコマンドを入力", ""));
    for (const script of state.payload.local_assets?.scripts || []) {
      control.append(new Option(script.name, script.id));
    }
    control.value = value ?? "";
  } else if (field.kind === "select") {
    control = document.createElement("select");
    for (const option of field.options || []) control.append(new Option(option.label, option.value));
    control.value = value ?? "";
  } else if (field.kind === "boolean") {
    label.className = "switch-row";
    title.innerHTML = `<strong>${escapeHtml(field.label)}</strong>`;
    control = document.createElement("input"); control.type = "checkbox"; control.setAttribute("role", "switch"); control.checked = Boolean(value);
  } else if (field.kind === "textarea" || field.kind === "lines") {
    control = document.createElement("textarea"); control.value = field.kind === "lines" && Array.isArray(value) ? value.join("\n") : (value ?? "");
  } else {
    control = document.createElement("input");
    control.type = field.kind === "number" ? "number" : field.kind === "url" ? "url" : "text";
    control.value = value ?? "";
  }
  control.classList.add("field-control");
  if (field.required) control.required = true;
  label.append(control);
  return label;
}

function parameterHelp(message) {
  const wrapper = document.createElement("span");
  wrapper.className = "parameter-help";
  const button = document.createElement("button");
  button.type = "button";
  button.className = "parameter-help-button";
  button.textContent = "?";
  button.setAttribute("aria-label", "このパラメータの説明");
  button.setAttribute("aria-expanded", "false");
  const bubble = document.createElement("span");
  bubble.className = "parameter-help-bubble";
  bubble.id = uid("parameter_help");
  bubble.setAttribute("role", "tooltip");
  bubble.textContent = message;
  bubble.hidden = true;
  button.setAttribute("aria-controls", bubble.id);
  button.addEventListener("click", (event) => {
    event.preventDefault();
    event.stopPropagation();
    const willOpen = bubble.hidden;
    closeParameterHelp();
    bubble.hidden = !willOpen;
    button.setAttribute("aria-expanded", String(willOpen));
  });
  wrapper.append(button, bubble);
  return wrapper;
}

function closeParameterHelp() {
  $$(".parameter-help-bubble:not([hidden])").forEach((bubble) => {
    bubble.hidden = true;
    bubble.previousElementSibling?.setAttribute("aria-expanded", "false");
  });
}

function compatibleActionPresets(field) {
  return state.payload.config.action_presets.filter((preset) => {
    const catalog = state.payload.catalog.find((item) => item.type === preset.action_type);
    if (field.acceptsValue && !catalog?.accepts_value) return false;
    if (field.actionTypes?.length && !field.actionTypes.includes(preset.action_type)) return false;
    return true;
  });
}

function actionPresetPicker(label, field, value) {
  label.classList.add("action-picker-field");
  const search = document.createElement("input");
  search.type = "search";
  search.className = "field-control action-picker-search";
  search.placeholder = "名前・種類で検索";
  search.autocomplete = "off";
  const select = document.createElement("select");
  select.className = "field-control action-picker-select";
  select.dataset.valueControl = "true";
  select.size = 6;
  const count = document.createElement("small");
  count.className = "action-picker-count";
  const presets = compatibleActionPresets(field);
  const localScripts = field.includeLocalScripts ? (state.payload.local_assets?.scripts || []) : [];
  const currentPreset = state.payload.config.action_presets.find((preset) => preset.id === value);
  if (currentPreset && !presets.some((preset) => preset.id === currentPreset.id)) {
    presets.unshift(currentPreset);
  }
  let selectedId = value ?? "";

  const rebuild = () => {
    const query = search.value.trim().toLocaleLowerCase("ja");
    const matches = presets.filter((preset) => {
      const catalog = state.payload.catalog.find((item) => item.type === preset.action_type);
      return !query || `${preset.name} ${preset.action_type} ${catalog?.name || ""}`.toLocaleLowerCase("ja").includes(query);
    });
    const matchingScripts = localScripts.filter((script) => {
      return !query || `${script.name} script.run`.toLocaleLowerCase("ja").includes(query);
    });
    select.replaceChildren();
    if (field.allowEmpty) select.append(new Option(field.emptyLabel || "割り当てなし", ""));
    if (matchingScripts.length) {
      const scriptGroup = document.createElement("optgroup");
      scriptGroup.label = `ローカルスクリプトから追加（${matchingScripts.length}）`;
      for (const script of matchingScripts) {
        scriptGroup.append(new Option(`${script.name} — 選択時にプリセット作成`, `${localScriptActionPrefix}${script.id}`));
      }
      select.append(scriptGroup);
    }
    const grouped = new Map();
    for (const preset of matches) {
      const catalog = state.payload.catalog.find((item) => item.type === preset.action_type);
      const groupName = catalog?.name || preset.action_type;
      if (!grouped.has(groupName)) grouped.set(groupName, []);
      grouped.get(groupName).push(preset);
    }
    for (const [groupName, items] of grouped) {
      const group = document.createElement("optgroup");
      group.label = `${groupName}（${items.length}）`;
      for (const preset of items) {
        const suffix = preset.support?.supported === false ? " — 利用不可" : "";
        group.append(new Option(`${preset.name}${suffix}`, preset.id));
      }
      select.append(group);
    }
    const selectedScriptVisible = matchingScripts.some((script) => `${localScriptActionPrefix}${script.id}` === selectedId);
    if (selectedId && !selectedScriptVisible && !matches.some((preset) => preset.id === selectedId)) {
      const selected = presets.find((preset) => preset.id === selectedId);
      if (selected) {
        const group = document.createElement("optgroup");
        group.label = "現在の選択";
        group.append(new Option(selected.name, selected.id));
        select.prepend(group);
      }
    }
    if (!selectedId && !field.allowEmpty && matches.length) selectedId = matches[0].id;
    select.value = selectedId;
    count.textContent = `${matches.length + matchingScripts.length} / ${presets.length + localScripts.length}件`;
    if (!matches.length && !matchingScripts.length) count.textContent += " — 一致する候補がありません";
  };

  search.addEventListener("input", rebuild);
  select.addEventListener("change", () => { selectedId = select.value; });
  label.append(search, count, select);
  rebuild();
  return label;
}

function ensureLocalScriptAction(selectedId) {
  if (!String(selectedId || "").startsWith(localScriptActionPrefix)) return selectedId;
  const scriptId = selectedId.slice(localScriptActionPrefix.length);
  const existing = state.payload.config.action_presets.find((preset) => preset.action_type === "script.run" && preset.config?.script_file === scriptId);
  if (existing) return existing.id;
  const script = (state.payload.local_assets?.scripts || []).find((item) => item.id === scriptId);
  if (!script) return "";
  const config = { script_file: script.id };
  if (script.run_in_terminal) config.run_in_terminal = true;
  if (script.keep_terminal_open) config.keep_terminal_open = true;
  const preset = {
    id: uid("action"),
    name: script.name,
    action_type: "script.run",
    config,
    enabled: true,
    privileged: false,
  };
  state.payload.config.action_presets.push(preset);
  return preset.id;
}

function readDynamicFields(containerSelector) {
  const result = {};
  for (const label of $$(`${containerSelector} > label[data-key]`)) {
    const control = label.querySelector("[data-value-control]") || label.querySelector("input, select, textarea");
    const kind = label.dataset.kind;
    let value;
    if (kind === "boolean") value = control.checked;
    else if (kind === "number") value = control.value === "" ? null : Number(control.value);
    else if (kind === "lines") value = control.value.split(/\r?\n/).map((item) => item.trim()).filter(Boolean);
    else value = control.value;
    if (value !== "" && value !== null) result[label.dataset.key] = value;
  }
  return result;
}

function openComponentDialog(profileId, workspaceId, componentId = null) {
  const workspace = findWorkspace(profileId, workspaceId);
  const component = componentId ? workspace.components.find((item) => item.id === componentId) : null;
  state.editingComponent = { profileId, workspaceId, componentId };
  $("#componentDialogTitle").textContent = component ? "部品を編集" : "部品を追加";
  const typeSelect = $("#componentType");
  typeSelect.replaceChildren();
  for (const [value, label] of Object.entries(componentLabels)) typeSelect.append(new Option(label, value));
  typeSelect.value = component?.type || "button";
  $("#componentLabel").value = component?.label || "";
  renderComponentIconPicker(component?.icon || "");
  $("#componentSize").value = component?.size || "medium";
  renderComponentFields(component?.config || {});
  $("#componentDialog").showModal();
}

function renderComponentIconPicker(selectedIcon = "") {
  const select = $("#componentIcon");
  const picker = $("#componentIconPicker");
  select.replaceChildren();
  picker.replaceChildren();
  const choices = [
    ...builtInIcons.map(([id, label]) => ({ id, label })),
    ...(state.payload.local_assets?.icons || []).map((item) => ({ id: item.id, label: item.name })),
  ];
  if (selectedIcon && !choices.some((item) => item.id === selectedIcon)) {
    choices.push({ id: selectedIcon, label: `${selectedIcon}（既存）` });
  }
  for (const choice of choices) {
    select.append(new Option(choice.label, choice.id));
    const button = document.createElement("button");
    button.type = "button";
    button.className = "icon-choice";
    button.classList.toggle("selected", choice.id === selectedIcon);
    button.title = choice.label;
    button.innerHTML = adminIconMarkup(choice.id, "button");
    button.addEventListener("click", () => {
      select.value = choice.id;
      picker.querySelectorAll(".icon-choice").forEach((item) => item.classList.toggle("selected", item === button));
    });
    picker.append(button);
  }
  select.value = selectedIcon;
  select.onchange = () => {
    picker.querySelectorAll(".icon-choice").forEach((item, index) => item.classList.toggle("selected", choices[index]?.id === select.value));
  };
  $("#iconDirectoryPath").textContent = state.payload.local_assets?.icon_directory || "local_assets/icons";
}

function adminIconMarkup(icon, fallback = "button") {
  if (String(icon || "").startsWith("asset:")) {
    const name = String(icon).slice("asset:".length);
    return `<img src="/user-icons/${encodeURIComponent(name)}" alt="" loading="lazy">`;
  }
  return `<span aria-hidden="true">${escapeHtml(iconGlyphs[icon] || componentLabels[fallback]?.slice(0, 1) || "•")}</span>`;
}

function renderComponentFields(config = {}) {
  const type = $("#componentType").value;
  const container = $("#componentDynamicFields");
  container.replaceChildren();
  const add = (key, label, kind, value, options = [], extra = {}) => {
    const descriptor = { key, label, kind, options, ...extra };
    descriptor.help ||= componentParameterHelp[`${type}.${key}`] || componentParameterHelp[key];
    container.append(fieldControl(descriptor, value));
  };
  if (["button", "slider", "dial"].includes(type)) {
    const actionField = { acceptsValue: type !== "button", includeLocalScripts: type === "button" };
    const firstCompatible = compatibleActionPresets(actionField)[0]?.id || "";
    add("action_preset_id", "アクションプリセット", "action", config.action_preset_id || firstCompatible, [], actionField);
  }
  if (type === "button") {
    add("interaction", "操作方法", "select", config.interaction || "tap", [{ value: "tap", label: "タップ" }, { value: "toggle", label: "トグル" }, { value: "long_press", label: "長押し" }]);
    add("hold_ms", "長押し時間（ms）", "number", config.hold_ms ?? 800);
  }
  if (["slider", "dial"].includes(type)) {
    add("min", "最小値", "number", config.min ?? 0); add("max", "最大値", "number", config.max ?? 100); add("step", "刻み", "number", config.step ?? 1); add("value", "初期値", "number", config.value ?? 50);
    add("haptic_frequency_hz", "触覚フィードバック上限（Hz、0で無効）", "number", config.haptic_frequency_hz ?? 8);
    add("haptic_step", "触覚を発火する値の間隔", "number", config.haptic_step ?? config.step ?? 1);
  }
  if (type === "touchpad") {
    add("sensitivity", "基本感度", "number", config.sensitivity ?? 1); add("acceleration", "加速", "number", config.acceleration ?? .15); add("scroll_sensitivity", "スクロール感度", "number", config.scroll_sensitivity ?? 1); add("hold_to_drag_ms", "ドラッグ開始長押し（ms）", "number", config.hold_to_drag_ms ?? 320);
    add("interpolation_ms", "移動の補間時間（ms、0で無効）", "number", config.interpolation_ms ?? 8);
    add("inertia_delay_ms", "途切れ判定時間（ms）", "number", config.inertia_delay_ms ?? 24);
    add("inertia_ms", "途切れ時の慣性時間（ms、0で無効）", "number", config.inertia_ms ?? 96);
    add("rotation_degrees", "操作方向", "select", String(config.rotation_degrees ?? 0), [{ value: "0", label: "0°（標準）" }, { value: "90", label: "90°（時計回り）" }, { value: "180", label: "180°" }, { value: "270", label: "270°（反時計回り）" }]);
    add("tap_to_click", "タップで左クリック", "boolean", config.tap_to_click ?? true); add("two_finger_tap_right_click", "2本指タップで右クリック", "boolean", config.two_finger_tap_right_click ?? true);
  }
  if (type === "keyboard") {
    add("placeholder", "入力欄の案内文", "text", config.placeholder || "PCの入力欄を選択してから、ここに入力");
  }
  if (type === "joystick") {
    add("output", "出力先", "select", config.output || "pointer", [{ value: "pointer", label: "マウスポインター" }, { value: "stream", label: "値／スクリプト" }]);
    add("deadzone", "デッドゾーン", "number", config.deadzone ?? .08); add("rate_hz", "送信周波数（Hz）", "number", config.rate_hz ?? 30); add("spring_return", "離したら中央へ戻す", "boolean", config.spring_return ?? true);
    add("pointer_speed", "最大ポインター速度（px/秒）", "number", config.pointer_speed ?? 600); add("pointer_curve", "ポインター加速カーブ", "number", config.pointer_curve ?? 1.4);
    add("action_preset_id", "ストリーム先の登録済みスクリプト（任意）", "action", config.action_preset_id || "", [], { actionTypes: ["script.run"], allowEmpty: true, emptyLabel: "割り当てなし（値の確認のみ）" });
  }
  if (type === "sensor") {
    add("rate_hz", "送信周波数（Hz）", "number", config.rate_hz ?? 30); add("action_preset_id", "ストリーム先の登録済みスクリプト（任意）", "action", config.action_preset_id || "", [], { actionTypes: ["script.run"], allowEmpty: true, emptyLabel: "割り当てなし（値の確認のみ）" });
  }
  if (type === "feedback") add("max_items", "表示件数", "number", config.max_items ?? 5);
}

function findWorkspace(profileId, workspaceId) {
  return state.payload.config.profiles.find((item) => item.id === profileId).workspaces.find((item) => item.id === workspaceId);
}

function simpleNameDialog(title, value, callback) {
  state.simpleCallback = callback;
  $("#simpleDialogTitle").textContent = title;
  $("#simpleName").value = value;
  $("#simpleDialog").showModal();
  setTimeout(() => $("#simpleName").select(), 0);
}

function setValueUnlessFocused(selector, value) {
  const element = $(selector);
  if (document.activeElement !== element) element.value = value ?? "";
}

function toast(message, error = false) {
  const element = $("#toast");
  element.textContent = message;
  element.classList.toggle("error", error);
  element.classList.add("visible");
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => element.classList.remove("visible"), 2800);
}

function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>'"]/g, (char) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", "'": "&#39;", '"': "&quot;" }[char]));
}
function formatDate(value) { try { return new Date(value).toLocaleString(); } catch { return value || "—"; } }

function selectSection(name) {
  $$('.nav-item').forEach((item) => item.classList.toggle("active", item.dataset.section === name));
  $$('.admin-section').forEach((section) => section.classList.toggle("active", section.id === `section-${name}`));
}

function showLifecycleOverlay(action) {
  const restarting = action === "restart";
  $("#lifecycleOverlayTitle").textContent = restarting ? "Praxisを再起動しています" : "Praxisを終了しました";
  $("#lifecycleOverlayMessage").textContent = restarting
    ? "サーバーの再開後、この画面を自動的に更新します。"
    : "スマートフォンとの接続を閉じました。このタブは閉じて構いません。";
  $(".lifecycle-spinner").hidden = !restarting;
  $("#lifecycleReloadButton").hidden = true;
  $("#lifecycleOverlay").hidden = false;
}

async function waitForRestart(previousInstanceId) {
  const deadline = Date.now() + 30000;
  while (Date.now() < deadline) {
    await new Promise((resolve) => setTimeout(resolve, 300));
    try {
      const response = await fetch("/api/info", { cache: "no-store" });
      if (!response.ok) continue;
      const payload = await response.json();
      if (payload.instance_id && payload.instance_id !== previousInstanceId) {
        location.replace("/admin");
        return;
      }
    } catch {}
  }
  $(".lifecycle-spinner").hidden = true;
  $("#lifecycleOverlayTitle").textContent = "再起動を確認できませんでした";
  $("#lifecycleOverlayMessage").textContent = "起動した端末のメッセージを確認してから、画面を再読み込みしてください。";
  $("#lifecycleReloadButton").hidden = false;
}

async function requestLifecycle(action) {
  const restarting = action === "restart";
  const actionLabel = restarting ? "再起動" : "終了";
  const confirmation = state.dirty
    ? `未保存の変更を保存してから、Praxisを${actionLabel}しますか？`
    : `Praxisを${actionLabel}しますか？`;
  if (!confirm(confirmation)) return;
  if (state.dirty && !(await save())) return;

  const previousInstanceId = state.payload.server.instance_id;
  $("#restartButton").disabled = true;
  $("#shutdownButton").disabled = true;
  $("#quickShutdownButton").disabled = true;
  try {
    await api("/api/admin/lifecycle", {
      method: "POST",
      body: JSON.stringify({ action }),
    });
    state.lifecycleRequested = action;
    clearInterval(state.pollTimer);
    clearTimeout(state.qrRefreshTimer);
    showLifecycleOverlay(action);
    if (restarting) await waitForRestart(previousInstanceId);
  } catch (error) {
    state.lifecycleRequested = null;
    renderSettings();
    toast(`${actionLabel}できません: ${error.message}`, true);
  }
}

document.addEventListener("click", (event) => {
  if (!event.target.closest(".parameter-help")) closeParameterHelp();
});
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape") closeParameterHelp();
});

$$('.nav-item').forEach((button) => button.addEventListener("click", () => selectSection(button.dataset.section)));

$("#saveButton").addEventListener("click", save);
$("#revertButton").addEventListener("click", revertChanges);
$("#restartButton").addEventListener("click", () => requestLifecycle("restart"));
$("#shutdownButton").addEventListener("click", () => requestLifecycle("shutdown"));
$("#quickShutdownButton").addEventListener("click", () => requestLifecycle("shutdown"));
$("#lifecycleReloadButton").addEventListener("click", () => location.reload());
$("#openShareFolderButton").addEventListener("click", async (event) => {
  const button = event.currentTarget;
  button.disabled = true;
  button.textContent = "開いています…";
  try {
    const result = await api("/api/admin/open-share", { method: "POST" });
    if (result.path) $("#resolvedTransferDir").textContent = result.path;
    toast(result.message, result.status !== "ok");
  } catch (error) {
    toast(error.message, true);
  } finally {
    button.textContent = "Shareフォルダを開く";
    button.disabled = !state.payload.capabilities.path_open?.supported;
  }
});
$("#hapticTestButton").addEventListener("click", async (event) => {
  const button = event.currentTarget;
  button.disabled = true;
  button.textContent = "テスト送信中…";
  try {
    const result = await api("/api/admin/test-haptics", { method: "POST" });
    toast(result.message, result.status !== "accepted");
  } catch (error) {
    toast(error.message, true);
  } finally {
    button.textContent = "スマホの振動をテスト";
    button.disabled = !state.payload?.server?.active_device_id;
  }
});
$("#disconnectButton").addEventListener("click", async () => { try { await api("/api/admin/disconnect", { method: "POST", body: JSON.stringify({}) }); await load(); toast("切断しました。"); } catch (error) { toast(error.message, true); } });
$("#addProfileButton").addEventListener("click", () => simpleNameDialog("プロファイルを追加", "新しいプロファイル", (name) => {
  state.payload.config.profiles.push({ id: uid("profile"), name, workspaces: [{ id: uid("workspace"), name: "クイック", icon: "square.grid.2x2", components: [] }] }); markDirty(); renderProfiles(); renderDevices();
}));
$("#addActionButton").addEventListener("click", () => openActionDialog());
$("#actionType").addEventListener("change", () => renderActionFields({}));
$("#componentType").addEventListener("change", () => renderComponentFields({}));

$("#actionForm").addEventListener("submit", (event) => {
  event.preventDefault();
  if (!event.target.reportValidity()) return;
  const existing = state.editingActionId ? state.payload.config.action_presets.find((item) => item.id === state.editingActionId) : null;
  const preset = existing || { id: uid("action") };
  preset.name = $("#actionName").value.trim();
  preset.action_type = $("#actionType").value;
  preset.config = readDynamicFields("#actionDynamicFields");
  preset.enabled = $("#actionEnabled").checked;
  preset.privileged = $("#actionPrivileged").checked;
  if (!existing) state.payload.config.action_presets.push(preset);
  markDirty(); $("#actionDialog").close(); renderActions(); renderProfiles();
});

$("#componentForm").addEventListener("submit", (event) => {
  event.preventDefault();
  if (!event.target.reportValidity()) return;
  const { profileId, workspaceId, componentId } = state.editingComponent;
  const workspace = findWorkspace(profileId, workspaceId);
  const existing = componentId ? workspace.components.find((item) => item.id === componentId) : null;
  const component = existing || { id: uid("component") };
  component.type = $("#componentType").value;
  component.label = $("#componentLabel").value.trim() || componentLabels[component.type];
  component.icon = $("#componentIcon").value.trim();
  component.size = $("#componentSize").value;
  component.config = readDynamicFields("#componentDynamicFields");
  if (component.config.action_preset_id) {
    component.config.action_preset_id = ensureLocalScriptAction(component.config.action_preset_id);
  }
  if (!existing) workspace.components.push(component);
  markDirty(); $("#componentDialog").close(); renderProfiles(); renderActions();
});

$("#simpleForm").addEventListener("submit", (event) => {
  event.preventDefault();
  const value = $("#simpleName").value.trim();
  if (!value) return;
  state.simpleCallback?.(value);
  state.simpleCallback = null;
  $("#simpleDialog").close();
});

for (const [selector, key, parser] of [
  ["#displayNameInput", "display_name", String],
  ["#localHostnameInput", "local_hostname", (value) => String(value).trim().toLowerCase().replace(/\.local$/, "")],
  ["#transferDirInput", "transfer_directory", String],
  ["#maxUploadInput", "max_upload_mb", Number],
]) {
  $(selector).addEventListener("input", (event) => { state.payload.config.server[key] = parser(event.target.value); markDirty(); });
}
$("#hideUnsupportedInput").addEventListener("change", (event) => { state.payload.config.server.hide_unsupported_mobile_components = event.target.checked; markDirty(); });
$("#refreshNetworksButton").addEventListener("click", async (event) => {
  event.currentTarget.disabled = true;
  await load();
  await generateQr({ quiet: true });
  event.currentTarget.disabled = false;
});
$("#allowPrivilegedInput").addEventListener("change", (event) => {
  if (event.target.checked && !confirm("管理者権限コマンドを許可すると、登録済みスクリプトの影響範囲が大きくなります。続行しますか？")) { event.target.checked = false; return; }
  state.payload.config.server.allow_privileged_scripts = event.target.checked; markDirty();
});

document.addEventListener("visibilitychange", async () => {
  if (document.hidden) return;
  const refreshed = await load({ quiet: true });
  if (refreshed && !state.qrExpiresAt && !state.qrGenerating && !state.qrRefreshTimer) {
    generateQr({ quiet: true });
  }
});

addEventListener("beforeunload", (event) => {
  clearTimeout(state.qrRefreshTimer);
  if (state.dirty) { event.preventDefault(); event.returnValue = ""; }
});

load().then((loaded) => {
  if (loaded) {
    generateQr();
    const url = new URL(location.href);
    if (url.searchParams.has("restart-required")) {
      selectSection("settings");
      toast("ディスク上のコードが更新されています。「Praxisを再起動」を押してください。", true);
      history.replaceState(null, "", "/admin");
      $("#restartButton").focus();
    }
  }
  state.pollTimer = setInterval(async () => {
    const refreshed = await load({ quiet: true });
    if (refreshed && !state.qrExpiresAt && !state.qrGenerating && !state.qrRefreshTimer) {
      generateQr({ quiet: true });
    }
  }, 3500);
});
