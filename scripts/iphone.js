(() => {
  "use strict";
  const get = id => document.getElementById(id);
  let ticket = location.hash.slice(1), setup = "";
  history.replaceState(null, "", location.pathname);
  // A later scan may navigate the existing tab to another fragment without a load.
  window.addEventListener("hashchange", () => {
    if (/^#[a-zA-Z0-9_-]{32}$/.test(location.hash)) location.reload();
  });
  const install = get("install"), repair = get("repair"), status = get("status");
  get("address").textContent = location.host;
  const expired = () => {
    ticket = setup = get("setup").value = "";
    for (const id of ["again", "steps", "hint", "install", "repairOption"]) get(id).hidden = true;
    status.textContent = "On your PC, open PraxisMail and scan a new iPhone QR.";
  };
  if (!/^[a-zA-Z0-9_-]{32}$/.test(ticket) || !isSecureContext) return expired();
  install.disabled = repair.disabled = false;
  async function redeem() {
    const response = await fetch("/api/mail/iphone-install", {
      method: "POST", cache: "no-store", redirect: "error", credentials: "omit",
      headers: {"X-Praxis-Install": ticket}
    });
    if (!response.ok) throw new Error("Setup expired");
    const {key} = await response.json();
    if (!/^[a-zA-Z0-9_-]{43}$/.test(key)) throw new Error("Invalid setup");
    ticket = "";
    setup = location.origin + "|" + key;
    return new Blob([setup], {type: "text/plain"});
  }
  function done() {
    get("manual").hidden = true;
    get("setup").value = "";
    status.textContent = "Setup copied. Paste the whole line, including the part after |.";
  }
  get("copy").onclick = async () => {
    try {
      await navigator.clipboard.writeText(setup);
      done();
    } catch {
      get("manual").hidden = false;
      get("setup").value = setup;
      get("setup").select();
      status.textContent = "Copy the selected text, then open the shortcut.";
    }
  };
  async function configure(existing) {
    install.disabled = repair.disabled = true;
    status.textContent = "Connecting…";
    // On Safari clipboard access must start during the tap, before the fetch resolves.
    const payload = redeem();
    const ready = payload.then(() => true, () => false);
    let copied = false;
    try {
      await navigator.clipboard.write([new ClipboardItem({"text/plain": payload})]);
      copied = true;
    } catch { /* An explicit copy button also works on older versions of Safari. */ }
    if (!await ready) return expired();
    install.hidden = get("repairOption").hidden = true;
    get("newSteps").hidden = get("downloadSection").hidden = existing;
    get("repairSteps").hidden = get("keepSetup").hidden = !existing;
    get("steps").hidden = get("again").hidden = false;
    get("hint").textContent = existing
      ? "If you opened PraxisMail by itself, Connected confirms the test. To send, share one photo from Photos."
      : "In Shortcuts, tap the new PraxisMail to test. If asked, paste again. No photo is sent during the test.";
    setTimeout(expired, 300000);
    if (copied) {
      done();
      if (!existing) get("download").click();
    } else {
      get("copy").textContent = "Copy setup";
      get("download").textContent = "Download shortcut";
      status.textContent = existing ? "Tap Copy setup before returning to the prompt." : "Tap Copy setup, then Download shortcut.";
    }
  }
  install.onclick = () => configure(false);
  repair.onclick = () => configure(true);
  window.addEventListener("pagehide", expired);
})();
