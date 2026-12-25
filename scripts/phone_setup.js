"use strict";
const byId = id => document.getElementById(id);
let codeOnly = false;
function showQR(id, src) {
  if (id === "webQR" || id === "certQR") {
    byId(id === "certQR" ? "enlargeCert" : "enlarge").hidden = !src;
    const dialog = byId("largeQR");
    if (dialog.open && dialog.dataset.source === id && byId("fullWebQR").getAttribute("src") !== src) {
      dialog.close();
    }
  }
  const img = byId(id);
  if (!src) img.removeAttribute("src");
  else if (img.getAttribute("src") !== src) img.src = src;
  img.hidden = !src;
}
const duration = seconds => seconds >= 60 ? Math.ceil(seconds / 60) + " min" : seconds + " s";
function render(s) {
  window.PraxisMail?.pc(s.web === "wifi");
  codeOnly = s.pwaOnly;
  byId("host").textContent = "v" + s.version + "  ·  " + s.address;
  byId("editShortcuts").hidden = !s.web || !byId("apkPanel").hidden;
  byId("choice").hidden = !s.hasAPK;
  byId("fingerprint").textContent = s.fingerprint || "";
  showQR("certQR", s.certQR);
  byId("certOff").hidden = !!s.certQR;
  byId("certOff").textContent = "Certificate link expired";
  byId("certStatus").textContent = !s.certQR ? "Select New certificate QR."
    : s.certRequested ? "Certificate requested · Check your downloads"
    : "Download link expires in " + duration(s.certSeconds);
  byId("file").textContent = "Praxis-Preview.apk  ·  " + s.size + " MB  ·  SHA-256";
  byId("hash").textContent = s.sha256;
  showQR("apkQR", s.apkQR);
  byId("expired").hidden = !!s.apkQR;
  byId("expired").textContent = "Download closed";
  byId("hide").hidden = !s.apkQR;
  byId("apkStatus").textContent = s.apkQR ? "Android 12+  ·  Expires in " + duration(s.apkSeconds) : "Select New QR to share again.";
  const active = !!s.web;
  const local = s.web === "pc";
  const hasCode = !!s.webCode;
  const install = s.pwaOnly && active && !s.connected && !hasCode;
  byId("digits").hidden = !hasCode;
  byId("number").textContent = hasCode ? s.webCode.slice(0, 4) + " " + s.webCode.slice(4) : "";
  showQR("webQR", install ? s.installQR : s.webQR);
  byId("phone").hidden = active;
  byId("webState").hidden = !active || !!s.webQR || hasCode || install;
  byId("webState").textContent = s.connected ? "Connected" : local ? "PC only" : "No active code";
  byId("start").hidden = active && !local;
  byId("local").hidden = active || s.pwaOnly;
  byId("stop").hidden = !active;
  byId("forget").hidden = !s.canForget;
  byId("pair").hidden = !active || local || s.connected || s.pwaOnly;
  byId("code").hidden = !active || local || s.connected;
  byId("code").textContent = hasCode ? "New code" : "Show code";
  byId("code").classList.toggle("primary", hasCode || !!s.pwaOnly);
  byId("pair").classList.toggle("primary", !hasCode);
  byId("webIntro").textContent = local ? "PC only. Start Web to switch to your phone."
    : hasCode ? "Open Praxis on your phone. No camera needed."
    : s.webQR ? "Scan to open in your browser, or choose Show code."
    : s.connected ? "Connected. You can now control this PC."
    : active ? "Need to connect? Select New Web QR." : "Start Web after installing the certificate.";
  byId("webStatus").textContent = !active ? "HTTPS off" : local ? "PC trial · " + duration(s.webSeconds)
    : s.connected ? "Connected via HTTPS"
    : hasCode ? "Single use · " + Math.floor(s.codeSeconds / 60) + ":" + String(s.codeSeconds % 60).padStart(2,"0")
    : s.webQR ? (s.webReached ? "HTTPS reached" : "HTTPS · Single use") + " · " + duration(s.pairSeconds)
    : "HTTPS on · New devices need a new QR";
  byId("webNote").textContent = local ? "Start Web switches from this PC to your phone."
    : s.connected ? "Add Praxis to your home screen from the browser menu."
    : hasCode ? "Already installed? Open Praxis from your home screen. Otherwise, open " + s.httpsOrigin + "/mobile on your phone."
    : "For the home screen app, select Show code and enter the 8 digits on your phone.";
  if (s.pwaOnly) {
    byId("webQR").alt = "Install Praxis on this phone";
    if (install) {
      byId("webIntro").textContent = "Scan to install. Then select Show code.";
      byId("webStatus").textContent = "Already installed? Open Praxis PC and select Show code.";
    }
    byId("webNote").textContent = s.connected ? "Keep Praxis running. Choose Stop Web to disconnect."
      : active ? s.httpsOrigin + "/static/add.html" : "Choose Start Web to connect your phone.";
  }
}
function chooseApp(apk) {
  byId("pwaTab").setAttribute("aria-pressed", String(!apk));
  byId("apkTab").setAttribute("aria-pressed", String(apk));
  byId("webPanel").hidden = apk;
  byId("apkPanel").hidden = !apk;
  byId("editShortcuts").hidden = apk || byId("stop").hidden;
}
byId("editShortcuts").onclick = () => PraxisShortcuts.open("/setup/shortcuts");
byId("pwaTab").onclick = () => chooseApp(false);
function enlargeQR(id) {
  const certificate = id === "certQR";
  const dialog = byId("largeQR");
  dialog.dataset.source = id;
  byId("largeTitle").textContent = certificate ? "Trust this PC" : "Open Praxis";
  byId("largeNote").textContent = certificate
    ? "Download with your phone camera. Close this view to check the SHA-256 fingerprint before installing."
    : codeOnly ? "Scan with your phone camera, then add Praxis to your home screen."
    : "In Praxis, tap Take QR photo and capture the whole square.";
  byId("fullWebQR").alt = byId(id).alt;
  showQR("fullWebQR", byId(id).getAttribute("src"));
  dialog.showModal();
}
byId("enlarge").onclick = () => enlargeQR("webQR");
byId("enlargeCert").onclick = () => enlargeQR("certQR");
byId("largeQR").onclose = () => showQR("fullWebQR", null);
byId("closeQR").onclick = () => byId("largeQR").close();
byId("apkTab").onclick = () => chooseApp(true);
byId("instructions").onclick = () => byId("guide").showModal();
byId("done").onclick = () => byId("guide").close();
let busy = false;
async function update(action) {
  if (busy) return;
  if (action === "forget" && !confirm("Disconnect and forget all phones? Each phone will need a new code.")) return;
  busy = true;
  if (action) document.querySelectorAll("main button").forEach(b => b.disabled = true);
  try {
    const res = await fetch("/setup/" + (action || "state"), {method: action ? "POST" : "GET",cache:"no-store"});
    if (!res.ok) throw Error();
    if (action === "pc") {
      const next = new URL(res.url);
      if (!res.redirected || next.origin !== location.origin || next.pathname !== "/pair") throw Error();
      location.assign(next.href);
      return;
    }
    render(await res.json());
    byId("error").hidden = true;
  } catch {
    window.PraxisMail?.pc(false);
    showQR("apkQR", null);
    showQR("certQR", null);
    showQR("webQR", null);
    byId("number").textContent = "";
    byId("digits").hidden = true;
    byId("error").textContent = "Setup is unavailable. Check the PC connection, then reopen Phone setup.";
    byId("error").hidden = false;
  } finally {
    if (action) document.querySelectorAll("main button").forEach(b => b.disabled = false);
    busy = false;
  }
}
document.querySelectorAll("[data-action]").forEach(el => el.addEventListener("click", () => update(el.dataset.action)));
update();
setInterval(() => { if (!document.hidden) update(); }, 3000);
document.addEventListener("visibilitychange", () => { if (!document.hidden) update(); });
