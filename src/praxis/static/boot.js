(function () {
  "use strict";

  const boot = {
    mobileStarted: false,
    events: [],
    mark(stage, details = {}) {
      if (stage === "mobile_started") boot.mobileStarted = true;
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
    if (title) title.textContent = "Safariで起動処理が停止しました";
    if (message) message.textContent = "ページを再読み込みしてください。改善しない場合はSafariの履歴とWebサイトデータから、このPCのデータを削除してください。";
    if (retry) {
      retry.hidden = false;
      retry.textContent = "ページを再読み込み";
      retry.addEventListener("click", () => location.reload(), { once: true });
    }
  }, 5000);
})();
