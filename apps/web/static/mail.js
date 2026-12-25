(() => {
  "use strict";
  const byId = id => document.getElementById(id);
  const pc = !!byId("mailPC"), guest = !!byId("mailJoin");
  if (!pc && !guest && !document.body.hasAttribute("data-mail")) return;
  const base = pc ? "/setup/mail/" : "/api/mail/";
  const entry = byId(pc ? "mailPC" : "mailButton");
  let readToken = () => null, guestToken = "", active = false, busy = false;
  let uploading = false, limits, inboxKey = "", live = false, currentDelivery = "";
  let seen = new Set(), recipientKey = null;
  const storage = "praxis.mail.guest";
  const setGuest = token => {
    guestToken = token;
    try {
      if (token) sessionStorage.setItem(storage, token);
      else sessionStorage.removeItem(storage);
    } catch {}
    byId("mailJoin").hidden = !!token;
    byId("mailPanel").hidden = !token;
    active = !!token;
    if (!token) reset();
  };
  if (!pc) {
    // All device names and incoming content are inserted separately as text nodes.
    const panel = document.createElement(guest ? "section" : "dialog");
    panel.id = "mailPanel";
    panel.setAttribute("aria-labelledby", "mailTitle");
    panel.innerHTML = [
      '<div class="mail-head"><h2 id="mailTitle">PraxisMail</h2>',
      '<button class="text-button" data-close type="button">' + (guest ? "Leave" : "Close") + '</button></div>',
      '<p id="mailMe"></p><p id="mailResult" role="status"></p><div id="mailDownload" hidden></div><div id="mailInbox"></div>',
      '<form id="mailCompose">',
      '<label class="mail-to">To<select class="field-control" id="mailTo" required></select></label>',
      '<textarea id="mailText" placeholder="Write a message" aria-label="Message" rows="4"></textarea>',
      '<div id="mailAttachment" hidden><span></span><button type="button" class="text-button">Remove</button></div>',
      '<input id="mailFile" type="file" hidden>',
      '<div class="mail-row"><button id="attachMail" type="button" class="secondary-button">Choose file</button>',
      '<button class="primary-button" id="sendMail" type="submit" disabled>Send</button></div>',
      '<p class="mail-help">Text or one file up to 25 MiB · Expires in 10 min</p>',
      '<p id="mailReceipt" role="status"></p></form>'
    ].join("");
    (guest ? document.querySelector("main") : document.body).append(panel);
    if (!guest) {
      const notice = document.createElement("button");
      notice.type = "button";
      notice.id = "mailNotice";
      notice.hidden = true;
      notice.setAttribute("aria-live", "polite");
      document.body.append(notice);
      byId("mailOnly").hidden = false;
    }
  }
  const panel = byId("mailPanel"), notice = byId("mailNotice");
  const result = text => { byId("mailResult").textContent = text; };
  const formatSize = size => size < 1024 ? size + " B" :
    size < 1048576 ? Math.ceil(size / 1024) + " KiB" : (size / 1048576).toFixed(1) + " MiB";

  // Some phone browsers need a second, direct gesture after an asynchronous download.
  function offerDownload(blob, name) {
    const tools = byId("mailDownload");
    const link = document.createElement("a");
    link.href = URL.createObjectURL(blob);
    link.download = name;
    link.textContent = "Download again";
    tools.replaceChildren(link);
    tools.hidden = false;
    link.click();
    result("Check Downloads in Files or your browser.");
    const file = new File([blob], name, {type: "application/octet-stream"});
    if (navigator.share && navigator.canShare?.({files: [file]})) {
      const share = document.createElement("button");
      share.type = "button";
      share.className = "text-button";
      share.textContent = "Share…";
      share.onclick = async () => {
        try { await navigator.share({files: [file]}); }
        catch (error) { if (error.name !== "AbortError") result("Use Download again to save."); }
      };
      tools.append(share);
    }
    setTimeout(() => {
      URL.revokeObjectURL(link.href);
      if (tools.contains(link)) { tools.replaceChildren(); tools.hidden = true; }
    }, 60000);
  }

  async function request(route, options = {}) {
    const token = readToken();
    const headers = new Headers(options.headers);
    if (token) headers.set("Authorization", "Bearer " + token);
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), route === "state" ? 7000 : 100000);
    try {
      const response = await fetch(base + route, {
        method: route === "state" ? "GET" : "POST", cache: "no-store", redirect: "error",
        ...options, headers, signal: controller.signal,
      });
      if (!response.ok) {
        const error = new Error((await response.json().catch(() => ({}))).detail || "Check your PC connection.");
        error.status = response.status;
        throw error;
      }
      if (response.headers.get("content-type") === "application/octet-stream") return await response.blob();
      return await response.json();
    } finally { clearTimeout(timer); }
  }

  function reveal() {
    if (!guest && !panel.open) panel.showModal();
    if (notice) notice.hidden = true;
    if (entry) entry.classList.remove("has-mail");
    panel.scrollTop = 0;
    void refresh();
  }
  function updateNotice() {
    if (!notice) return;
    notice.hidden = panel.open || !seen.size;
    notice.textContent = "PraxisMail · " + seen.size + (seen.size === 1 ? " new delivery" : " new deliveries") +
      (pc ? " · Open folder" : " · Review");
    entry.classList.toggle("has-mail", !notice.hidden);
  }
  async function openFolder() {
    const button = byId("mailOpenFolder");
    if (button.disabled) return;
    button.disabled = true;
    try {
      const answer = await request("open-folder");
      if (!answer.opened) result("Open this folder manually · " + answer.path);
      else result(seen.size ? "Folder opened. Choose Save & show to save a delivery." : "Opened · " + answer.path);
    } catch (error) { result(error.message); }
    finally { button.disabled = false; }
  }
  if (entry) {
    entry.onclick = reveal;
    notice.onclick = () => {
      reveal();
      if (pc) void openFolder();
    };
  }
  if (pc) byId("mailOpenFolder").onclick = openFolder;
  panel.addEventListener("close", updateNotice);
  panel.querySelector("[data-close]").onclick = async () => {
    if (!guest) return panel.close();
    try { await request("leave"); }
    catch (error) { if (error.status !== 401) return result("Could not leave. Check the connection and try again."); }
    setGuest("");
  };

  function renderInbox(items) {
    const key = items.map(item => item.id + item.saving).join();
    if (key === inboxKey) return;
    inboxKey = key;
    const incoming = items.some(item => !seen.has(item.id));
    seen = new Set(items.map(item => item.id));
    const inbox = byId("mailInbox");
    inbox.replaceChildren();
    for (const item of items) {
      const row = document.createElement("article");
      row.className = "mail-item";
      row.innerHTML = '<strong></strong><p></p><pre dir="auto"></pre><div class="mail-row">' +
        '<button type="button" class="secondary-button">Decline</button>' +
        '<button type="button" class="primary primary-button"></button></div>';
      row.querySelector("strong").textContent = "From " + item.from;
      row.querySelector("p").textContent = item.name + " · " + formatSize(item.size);
      const preview = row.querySelector("pre");
      preview.hidden = item.preview == null;
      preview.textContent = (item.preview || "") + (item.truncated ? "…" : "");
      const [decline, save] = row.querySelectorAll("button");
      save.textContent = item.saving ? "Saving…" : pc ? "Save & show" : "Save";
      save.disabled = decline.disabled = item.saving;
      async function respond(accept) {
        save.disabled = decline.disabled = true;
        try {
          const answer = await request((accept ? "save/" : "decline/") + item.id);
          if (!accept) result("Declined.");
          else if (pc) result((answer.opened ? "Saved · " : "Saved. Open this location manually · ") + answer.path);
          else offerDownload(answer, item.name);
          row.remove();
          void refresh();
        } catch (error) {
          result(error.message);
          save.disabled = decline.disabled = false;
        }
      }
      save.onclick = () => respond(true);
      decline.onclick = () => respond(false);
      inbox.append(row);
    }
    if (pc) byId("mailEmpty").hidden = !!items.length;
    updateNotice();
    if (incoming && (guest || panel.open)) {
      result("New delivery · Save or decline below.");
      if (guest) window.scrollTo(0, 0);
      else panel.scrollTop = 0;
    }
  }

  // The worker passes a single draft to this window, never an instruction to send.
  let draftFile = null;
  let pendingShare = null;
  function collectDraft() {
    const id = location.hash.slice("#share-".length);
    const errors = {
      large: "Choose a file up to 25 MiB or a shorter message.",
      multiple: "Share one file at a time.",
      invalid: "Could not read the share. Choose the file again."
    };
    const failed = () => { pendingShare = {error: errors[id] || errors.invalid}; };
    history.replaceState(null, "", location.pathname + location.search);
    const worker = navigator.serviceWorker?.controller;
    if (!worker || !/^[a-f0-9-]{36}$/.test(id)) return failed();
    const channel = new MessageChannel();
    const timer = setTimeout(() => { channel.port1.close(); failed(); }, 5000);
    channel.port1.onmessage = event => {
      channel.port1.close();
      clearTimeout(timer);
      if (event.data) pendingShare = event.data;
      else failed();
      void refresh();
    };
    worker.postMessage({type: "PICK_UP_SHARE", id}, [channel.port2]);
  }
  function displayDraft() {
    const draft = pendingShare;
    pendingShare = null;
    byId("mailTo").value = "";
    if (!draft.error) {
      draftFile = draft.file || null;
      byId("mailText").value = draft.text || "";
    }
    reveal();
    result(draft.error || "Choose a recipient, then tap Send.");
  }

  function installGuide() {
    const guide = document.createElement("details");
    guide.id = "mailSetup";
    guide.innerHTML = [
      '<summary>Share from Photos</summary>',
      '<p><strong>Android</strong> · Install Praxis PC in Chrome. Share a photo to Praxis PC or Praxis, choose a recipient, then tap Send.</p>',
      '<p><strong>iPhone</strong> · On the PC, open PraxisMail → Add iPhone shortcut. Scan the QR with Camera, tap Copy setup &amp; download, open the file and paste once.</p>',
      '<details><summary>Manual shortcut setup</summary>',
      '<p>Create a shortcut named PraxisMail. Turn on Show in Share Sheet and accept images and files.</p>',
      '<ol><li>Get Contents of URL · GET</li><li>Split Text · New Lines</li><li>Choose from List</li>',
      '<li>Get Contents of URL · POST. Set Request Body to Form.</li></ol>',
      '<p>Form fields · <b>to</b> (Text) = Chosen Item, <b>file</b> (File) = Shortcut Input.</p>',
      '<p>Add the same <b>X-Praxis-Key</b> header to both requests. The key lists recipients and sends only. Keep it private.</p>',
      '<button type="button" class="secondary-button" data-create>Create key</button>',
      '<button type="button" class="text-button destructive" data-revoke>Revoke key</button>',
      '<div data-secret hidden></div><p data-status role="status"></p></details>'
    ].join("");
    panel.append(guide);
    const status = guide.querySelector("[data-status]");
    function copyField(box, value, title, secret = false) {
      const field = document.createElement("input");
      field.readOnly = true;
      field.value = value;
      field.type = secret ? "password" : "text";
      field.setAttribute("aria-label", title);
      const button = document.createElement("button");
      button.type = "button";
      button.className = "text-button";
      button.textContent = "Copy " + title;
      button.onclick = async () => {
        try {
          await navigator.clipboard.writeText(value);
          status.textContent = title + " copied.";
        } catch {
          field.type = "text";
          field.select();
          status.textContent = "Select the field and copy it manually.";
        }
      };
      box.append(field, button);
    }
    const steps = guide.querySelectorAll("li");
    copyField(steps[0], location.origin + "/api/mail/ios/recipients", "GET URL");
    copyField(steps[3], location.origin + "/api/mail/ios/send", "POST URL");
    const box = guide.querySelector("[data-secret]");
    let timer;
    const hide = () => { clearTimeout(timer); box.replaceChildren(); box.hidden = true; };
    panel.addEventListener("close", () => { hide(); status.textContent = ""; guide.open = false; });
    async function changeKey(create) {
      if (!live || !readToken()) {
        status.textContent = "Reconnecting. Try again in a moment.";
        void refresh();
        return;
      }
      if (!confirm(create ? "Create a send-only key? This replaces this phone’s previous key." :
        "Stop this phone’s shortcut from sending?")) return;
      hide();
      try {
        const answer = await request(create ? "share-key" : "revoke-key");
        if (!panel.open) return;
        if (create) {
          box.hidden = false;
          copyField(box, answer.key, "key", true);
          timer = setTimeout(hide, 300000);
          box.scrollIntoView({block: "nearest"});
        }
        status.textContent = create ? "Copy the key now. It hides in 5 minutes or when you close PraxisMail." : "Key revoked.";
      } catch (error) { status.textContent = error.message; }
    }
    guide.querySelector("[data-create]").onclick = () => changeKey(true);
    guide.querySelector("[data-revoke]").onclick = () => changeKey(false);
  }

  function updateSend() {
    if (pc) return;
    const text = byId("mailText").value, file = draftFile || byId("mailFile").files[0];
    const tooLarge = limits && (file ? file.size > limits.maxFile :
      new TextEncoder().encode(text).length > limits.maxText);
    byId("mailText").hidden = !!file;
    byId("mailAttachment").hidden = !file;
    byId("mailAttachment").querySelector("span").textContent = file ? file.name + " · " + formatSize(file.size) : "";
    byId("attachMail").disabled = uploading || !!text.trim();
    byId("attachMail").textContent = file ? "Replace file" : "Choose file";
    byId("sendMail").disabled = !live || uploading || !byId("mailTo").value || (!file && !text.trim()) || !!tooLarge;
    const help = panel.querySelector(".mail-help");
    help.textContent = tooLarge ? (file ? "Choose a file up to 25 MiB." : "Shorten the message to 64 KiB.") :
      "Text or one file up to 25 MiB · Expires in 10 min";
    help.classList.toggle("destructive", !!tooLarge);
  }
  function renderPhone(state) {
    limits = state;
    byId("mailMe").textContent = "You · " + state.me;
    const select = byId("mailTo"), key = JSON.stringify(state.recipients);
    if (key !== recipientKey) {
      const previous = recipientKey === null ? "pc" : select.value;
      select.replaceChildren(new Option("Choose recipient", ""));
      for (const target of state.recipients) select.add(new Option(target.label, target.id));
      select.value = previous;
      if (!select.value) select.value = "";
      recipientKey = key;
    }
    if (pendingShare) displayDraft();
    if (state.receipt && state.receipt.id === currentDelivery) {
      byId("mailReceipt").textContent = ({
        waiting: "Waiting for the recipient…", declined: "Declined.", saved: "Saved on the PC.",
        download: "Sent to the recipient’s browser.", expired: "Delivery expired."
      })[state.receipt.status];
    }
    updateSend();
  }
  function clearInvite() {
    byId("guestInvite").hidden = true;
    byId("guestCode").textContent = "";
    byId("guestQR").removeAttribute("src");
    byId("mailInvite").textContent = "Invite phone";
  }
  function reset() {
    live = false;
    renderInbox([]);
    if (pc) { clearInvite(); clearIphone(); }
    if (!guest && panel.open) panel.close();
    if (!pc) {
      currentDelivery = "";
      recipientKey = null;
      byId("mailCompose").reset();
      byId("mailDownload").replaceChildren();
      byId("mailDownload").hidden = true;
      byId("mailReceipt").textContent = byId("mailMe").textContent = "";
    }
    result("");
  }
  function clearIphone() {
    byId("iphoneInvite").hidden = true;
    byId("iphoneQR").removeAttribute("src");
  }
  let iphoneRevision = 0;
  async function refresh() {
    if (!active || busy || document.hidden) return;
    const token = readToken();
    if (!pc && !token) {
      live = false;
      if (panel.open) result("Reconnecting to PraxisMail…");
      updateSend();
      return;
    }
    busy = true;
    const revision = iphoneRevision;
    try {
      const state = await request("state");
      if (!active || token !== readToken()) return;
      if (!live) result("");
      live = true;
      renderInbox(state.items);
      if (pc) {
        if (revision === iphoneRevision) {
          if (!state.iphonePending) clearIphone();
          byId("iphoneCancel").hidden = !state.iphonePending;
          byId("iphoneRevoke").hidden = !state.iphoneLinked;
          const statuses = {
            waiting: "Awaiting shortcut",
            verified: "Connection verified",
            missing: "No key received",
            rejected: "Key rejected",
            failed: "Transfer failed",
            sent: "Received"
          };
          byId("iphoneState").textContent = state.iphoneLinked ? statuses[state.iphoneStatus] || "Key issued" : "";
          byId("iphoneAdd").textContent = state.iphonePending ? "New QR" :
            state.iphoneLinked ? "Repair setup" : "Add iPhone shortcut";
          byId("iphoneInstructions").textContent = state.iphoneLinked
            ? "Seeing “Paste the setup copied in Safari”? Tap Copy setup only, return to the prompt, then paste and tap Done."
            : "Tap Copy setup & download. Paste the whole line in the setup field before adding the shortcut.";
        }
        byId("guestCount").textContent = String(state.guests);
        byId("mailEnd").hidden = !(state.guests || state.inviting);
        if (!state.inviting) clearInvite();
      } else renderPhone(state);
    } catch (error) {
      if (token !== readToken()) return;
      if (guest && error.status === 401) {
        setGuest("");
        byId("guestError").textContent = "Session ended. Ask for a new mail code.";
      } else {
        live = false;
        result("Reconnecting to PraxisMail…");
        updateSend();
      }
    } finally { busy = false; }
  }

  if (pc) {
    let pendingOpen = ["#mail", "#iphone"].includes(location.hash);
    const add = byId("iphoneAdd"), cancel = byId("iphoneCancel"), revoke = byId("iphoneRevoke");
    async function iphone(action) {
      if (action === "revoke" && !confirm("Stop the QR-installed shortcut from sending?")) return;
      add.disabled = cancel.disabled = revoke.disabled = true;
      try {
        const reply = await request("iphone-" + action);
        iphoneRevision++;
        clearIphone();
        if (action === "qr") {
          byId("iphoneQR").src = reply.qr;
          byId("iphoneInvite").hidden = cancel.hidden = false;
          byId("iphoneSetup").scrollIntoView({block: "nearest"});
        } else cancel.hidden = true;
        void refresh();
      } catch (error) { result(error.message); }
      finally { add.disabled = cancel.disabled = revoke.disabled = false; }
    }
    add.onclick = () => iphone("qr");
    cancel.onclick = () => iphone("cancel");
    revoke.onclick = () => iphone("revoke");
    window.addEventListener("hashchange", () => {
      if (active && ["#mail", "#iphone"].includes(location.hash)) reveal();
    });
    byId("mailInvite").onclick = async () => {
      const button = byId("mailInvite");
      button.disabled = true;
      try {
        const invite = await request("invite");
        byId("guestQR").src = invite.qr;
        byId("guestURL").textContent = invite.url;
        byId("guestCode").textContent = invite.code.slice(0, 4) + " " + invite.code.slice(4);
        byId("guestInvite").hidden = byId("mailEnd").hidden = false;
        button.textContent = "New mail code";
        byId("guestInvite").scrollIntoView({block: "nearest"});
      } catch (e) { result(e.message); }
      finally { button.disabled = false; }
    };
    byId("mailEnd").onclick = async () => {
      if (!confirm("Disconnect all mail-only phones and discard their pending deliveries?")) return;
      try { await request("end"); clearInvite(); void refresh(); }
      catch (error) { result(error.message); }
    };
    window.PraxisMail = {pc(enabled) {
      if (active === enabled) return;
      active = enabled;
      entry.hidden = !enabled;
      if (!enabled) return reset();
      if (pendingOpen) { pendingOpen = false; reveal(); }
      void refresh();
    }};
  } else {
    const text = byId("mailText"), file = byId("mailFile"), to = byId("mailTo");
    byId("attachMail").onclick = () => file.click();
    byId("mailAttachment").querySelector("button").onclick = () => { draftFile = null; file.value = ""; updateSend(); };
    text.oninput = to.onchange = updateSend;
    file.onchange = () => { if (file.files.length) draftFile = null; updateSend(); };
    byId("mailCompose").onsubmit = async event => {
      event.preventDefault();
      if (byId("sendMail").disabled || uploading || !readToken()) return;
      const attachment = draftFile || file.files[0], target = to.selectedOptions[0].text;
      const headers = {"X-Praxis-To": to.value, "Content-Type": attachment ? "application/octet-stream" : "text/plain;charset=UTF-8"};
      if (attachment) headers["X-Praxis-Name"] = encodeURIComponent(attachment.name);
      uploading = text.disabled = to.disabled = file.disabled = true;
      byId("mailAttachment").querySelector("button").disabled = true;
      updateSend();
      currentDelivery = "";
      byId("mailReceipt").textContent = "Sending to " + target + "…";
      try {
        const reply = await request("send", {headers, body: attachment || text.value});
        currentDelivery = reply.id;
        draftFile = null;
        file.value = text.value = "";
        byId("mailReceipt").textContent = "Waiting for the recipient…";
      } catch (error) { byId("mailReceipt").textContent = error.message; }
      finally {
        uploading = text.disabled = to.disabled = file.disabled = false;
        byId("mailAttachment").querySelector("button").disabled = false;
        updateSend();
      }
    };
    if (guest) {
      readToken = () => guestToken;
      let saved = "";
      try { saved = sessionStorage.getItem(storage) || ""; } catch {}
      setGuest(saved);
      byId("mailJoin").onsubmit = async event => {
        event.preventDefault();
        const button = byId("mailJoin").querySelector("button");
        button.disabled = true;
        const code = byId("joinDigits");
        try {
          const reply = await request("join", {headers: {
            "X-Praxis-Code": code.value, "X-Praxis-Name": encodeURIComponent(byId("guestName").value.trim()),
          }});
          code.value = "";
          byId("guestError").textContent = "";
          setGuest(reply.token);
          void refresh();
        } catch (error) { byId("guestError").textContent = error.message; }
        finally { button.disabled = false; }
      };
      void refresh();
    } else {
      installGuide();
      if (location.hash.startsWith("#share-")) collectDraft();
      window.PraxisMail = {start(getToken) {
        active = true;
        entry.hidden = false;
        readToken = getToken;
        void refresh();
      }};
    }
  }
  setInterval(refresh, 2500);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) void refresh(); });
})();
