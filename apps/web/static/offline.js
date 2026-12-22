(() => {
  "use strict";
  const status = document.querySelector("#offlineStatus");
  const retry = document.querySelector("#offlineRetry");
  document.querySelector("#offlineHost").textContent = location.host;
  let checking = false;
  let timer;
  let attempts = 0;
  // Probe the HTML only. The direct URL intentionally bypasses the launch
  // navigation handler, including the one in older installed service workers.
  async function probe() {
    if (checking || document.hidden) return;
    clearTimeout(timer);
    if (navigator.onLine === false) {
      status.textContent = "Join the same network as your PC, then reconnect.";
      return;
    }
    checking = true;
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 4000);
    try {
      const response = await fetch(retry.href, {
        signal: controller.signal, cache: "no-store", redirect: "error", credentials: "omit",
      });
      if (response.ok && (await response.text()).includes('id="connectionScreen"')) {
        location.replace(retry.href);
        return;
      }
      status.textContent = response.status === 404
        ? "PC reached. Select Start Web on the PC."
        : "PC reached. Check Praxis on your PC, then reconnect.";
    } catch {
      status.textContent = "Check that your PC shows this address and that both devices are on the same network.";
    } finally {
      checking = false;
      clearTimeout(timeout);
    }
    // Cover delayed Wi-Fi startup without repeatedly reloading or polling forever.
    if (++attempts < 3) timer = setTimeout(probe, 2000 * attempts);
  }
  function resume() {
    if (document.hidden || checking) return;
    attempts = 0;
    probe();
  }
  addEventListener("online", resume);
  document.addEventListener("visibilitychange", resume);
  addEventListener("pagehide", () => clearTimeout(timer));
  probe();
})();
