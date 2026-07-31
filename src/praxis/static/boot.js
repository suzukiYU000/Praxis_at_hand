(function () {
  "use strict";

  const pending = new Set();
  const boot = {
    mobileStarted: false,
    mark(stage, details = {}) {
      if (stage === "mobile_started") boot.mobileStarted = true;
      const image = new Image();
      pending.add(image);
      const release = () => pending.delete(image);
      image.addEventListener("load", release, { once: true });
      image.addEventListener("error", release, { once: true });
      const parameters = new URLSearchParams({ client_stage: stage, r: String(Date.now()) });
      for (const [key, value] of Object.entries(details)) {
        parameters.set(key, String(value).slice(0, 160));
      }
      image.src = `/api/info?${parameters}`;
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
    if (title) title.textContent = "Safariで起動処理が停止しました";
    if (message) message.textContent = "ページを再読み込みしてください。改善しない場合はSafariの履歴とWebサイトデータから、このPCのデータを削除してください。";
    if (retry) {
      retry.hidden = false;
      retry.textContent = "ページを再読み込み";
      retry.addEventListener("click", () => location.reload(), { once: true });
    }
  }, 5000);
})();
