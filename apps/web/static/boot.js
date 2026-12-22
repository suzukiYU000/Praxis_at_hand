(function () {
  "use strict";

  const reloadPage = () => location.reload();
  const boot = {
    mobileStarted: false,
    events: [],
    mark(stage, details = {}) {
      if (stage === "mobile_started") {
        boot.mobileStarted = true;
        document.querySelector("#retryButton")?.removeEventListener("click", reloadPage);
      }
      boot.events.push({ stage, details, at: Date.now() });
      if (boot.events.length > 50) boot.events.shift();
    },
  };

  globalThis.PraxisBoot = boot;
  globalThis.addEventListener("error", (event) => boot.mark("script_error", {
    message: event.message || "resource error",
    line: event.lineno || 0,
    column: event.colno || 0,
  }));
  globalThis.addEventListener("unhandledrejection", () => boot.mark("unhandled_rejection"));
  boot.mark("classic_started");

  globalThis.setTimeout(() => {
    if (boot.mobileStarted) return;
    const title = document.querySelector("#connectionTitle");
    const message = document.querySelector("#connectionMessage");
    const retry = document.querySelector("#retryButton");
    const failed = boot.events.some((event) => event.stage === "script_error");
    if (title) title.textContent = failed ? "Could not load Praxis" : "Still loading";
    if (message) message.textContent = failed
      ? "Check your PC connection and reload."
      : "If loading continues, check your connection and reload.";
    if (retry) {
      retry.hidden = false;
      retry.textContent = "Reload";
      retry.addEventListener("click", reloadPage, { once: true });
    }
  }, 5000);
})();
