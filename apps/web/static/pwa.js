(() => {
  "use strict";
  const button = document.querySelector("#appInstallButton");
  const dialog = document.querySelector("#appInstallDialog");
  const install = document.querySelector("#appNativeInstall");
  const update = document.querySelector("#appApplyUpdate");
  const status = document.querySelector("#appUpdateStatus");
  const standalone = matchMedia("(display-mode: standalone)");
  const ios = /iPhone|iPad|iPod/.test(navigator.userAgent) ||
    (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
  const nativeInstall = !ios && window.isSecureContext && typeof navigator.install === "function";
  let installPrompt = null;
  let waiting = null;
  let applying = false;
  let installed = false;
  const refreshButton = () => {
    install.hidden = installed || standalone.matches || !(nativeInstall || installPrompt);
    button.hidden = (standalone.matches || navigator.standalone) && !waiting;
    button.textContent = waiting ? "Update" : "Install";
  };
  document.querySelector("#appInstallSteps").innerHTML = ios
    ? "<li>Open the Safari share menu</li><li>Choose Add to Home Screen</li><li>Tap Add</li>"
    : "<li>Open the Chrome menu</li><li>Choose Add to Home screen</li><li>Choose Install if offered</li>";
  document.querySelector("#appConnectionNote").textContent = window.isSecureContext
    ? "Keep your PC connected to the same network."
    : "Offline startup and update notifications require HTTPS.";
  button.addEventListener("click", () => { button.closest?.("dialog")?.close(); dialog.showModal(); });
  standalone.addEventListener("change", refreshButton);
  addEventListener("beforeinstallprompt", (event) => {
    event.preventDefault();
    installPrompt = event;
    refreshButton();
  });
  addEventListener("appinstalled", () => {
    installed = true;
    installPrompt = null;
    status.textContent = "Installed. Open Praxis from your home screen.";
    refreshButton();
  });
  install.addEventListener("click", async () => {
    if (!installPrompt && !nativeInstall) return;
    install.disabled = true;
    try {
      const prompt = installPrompt;
      if (prompt) {
        await prompt.prompt();
        await prompt.userChoice;
      } else {
        await navigator.install();
      }
    } catch (error) {
      if (error.name !== "AbortError") status.textContent = "Use your browser menu to add Praxis to the home screen.";
    } finally {
      installPrompt = null;
      refreshButton();
      install.disabled = false;
    }
  });
  update.addEventListener("click", () => {
    if (!waiting) return;
    applying = true;
    update.disabled = true;
    status.textContent = "Updating…";
    waiting.postMessage({ type: "APPLY_UPDATE" });
  });
  if ("serviceWorker" in navigator && window.isSecureContext) {
    navigator.serviceWorker.addEventListener("controllerchange", () => {
      if (applying) location.reload();
    });
    navigator.serviceWorker.register("/sw.js", { updateViaCache: "none" }).then((registration) => {
      const checkUpdate = () => {
        waiting = navigator.serviceWorker.controller ? registration.waiting : null;
        update.hidden = !waiting;
        status.textContent = waiting ? "Update available. Praxis will reconnect after updating." : "";
        refreshButton();
      };
      checkUpdate();
      registration.addEventListener("updatefound", () => {
        registration.installing?.addEventListener("statechange", checkUpdate);
      });
    }).catch(() => { status.textContent = "Check your connection and reload."; });
  }
  if (document.documentElement.matches("[data-public], [data-code-only]")) { refreshButton(); return; }
  // Only use the token. A pasted or photographed URL must never redirect off-site.
  function pairingPath(value) {
    let url;
    const incomplete = "Use the full Web QR link, including the code after /pair?t=.";
    try {
      url = new URL(value.trim());
    } catch {
      throw new Error(incomplete);
    }
    if (url.pathname === "/mobile") {
      throw new Error("This address reopens Praxis. Get a new Web QR on your PC to connect.");
    }
    if (url.pathname.startsWith("/trust/") || url.pathname.startsWith("/download/") || url.pathname === "/setup") {
      throw new Error("Use the Web QR under Open Praxis on your PC.");
    }
    if (url.origin !== location.origin || url.username || url.password) {
      throw new Error("Use the Web QR for this PC (" + location.host + ").");
    }
    const tokens = url.searchParams.getAll("t");
    if (!["/pair", "/pair/start"].includes(url.pathname) || tokens.length !== 1 ||
        !/^[A-Za-z0-9_-]{1,512}$/.test(tokens[0])) throw new Error(incomplete);
    return "/pair?t=" + encodeURIComponent(tokens[0]);
  }

  function connectWithLink(value) {
    const path = pairingPath(value);
    // Keep the session inside the installed app, even when the OS handles links.
    const token = new URL(path, location.origin).searchParams.get("t");
    document.dispatchEvent(new CustomEvent("praxis:pair", { detail: token }));
  }

  const input = document.querySelector("#pairUrl");
  const linkError = document.querySelector("#pairUrlError");
  input.addEventListener("input", () => {
    input.removeAttribute("aria-invalid");
    linkError.textContent = "";
  });
  document.querySelector("#pairUrlForm").addEventListener("submit", (event) => {
    event.preventDefault();
    try {
      connectWithLink(input.value);
      input.value = "";
    } catch (error) {
      input.setAttribute("aria-invalid", "true");
      linkError.textContent = error.message;
      input.focus();
    }
  });

  // The OS camera returns a local file. No upload or persistent camera permission.
  async function openPhoto(file) {
    if (typeof createImageBitmap === "function") {
      try { return await createImageBitmap(file); } catch {}
    }
    const image = new Image();
    image.src = await new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onerror = () => reject(reader.error);
      reader.onload = () => resolve(reader.result);
      reader.readAsDataURL(file);
    });
    await image.decode();
    return image;
  }

  async function readWebQR(file) {
    const bitmap = await openPhoto(file);
    try {
      await import("/static/vendor/jsqr/jsQR.js?v=1");
      const canvas = document.createElement("canvas");
      const ctx = canvas.getContext("2d", { willReadFrequently: true });
      const side = Math.min(bitmap.width, bitmap.height);
      for (const [w, h, max] of [[bitmap.width, bitmap.height, 1200], [side, side, 900], [side * .65, side * .65, 1100]]) {
        const scale = Math.min(1, max / Math.max(w, h));
        const width = canvas.width = Math.max(1, Math.round(w * scale));
        const height = canvas.height = Math.max(1, Math.round(h * scale));
        ctx.drawImage(bitmap, (bitmap.width - w) / 2, (bitmap.height - h) / 2, w, h, 0, 0, width, height);
        const pixels = ctx.getImageData(0, 0, width, height);
        const result = window.jsQR(pixels.data, width, height);
        if (result) return result.data;
      }
      return null;
    } finally {
      bitmap.close?.();
    }
  }
  const take = document.querySelector("#takeQR");
  const photo = document.querySelector("#qrPhoto");
  const photoError = document.querySelector("#qrPhotoError");
  take.addEventListener("click", () => photo.click());
  photo.addEventListener("change", async () => {
    const file = photo.files[0];
    if (!file) return;
    photo.value = "";
    take.disabled = true;
    take.textContent = "Reading QR…";
    photoError.textContent = "";
    try {
      let value;
      try {
        value = await readWebQR(file);
      } catch {
        photoError.textContent = document.querySelector("#codeForm").hidden
          ? "Could not open this photo. Paste the Web QR link below."
          : "Could not read this photo. Select Show code on your PC instead.";
        return;
      }
      if (!value) {
        photoError.textContent = "No QR found. Tap the Web QR on your PC to enlarge it, then photograph the whole square.";
        return;
      }
      if (!document.querySelector("#pairOptions").hidden) connectWithLink(value);
    } catch (error) {
      photoError.textContent = error.message;
    } finally {
      take.disabled = false;
      take.textContent = "Take QR photo";
    }
  });
  refreshButton();
})();
