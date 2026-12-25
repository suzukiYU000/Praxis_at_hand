(() => {
  "use strict";
  document.querySelector("#pcAddress").textContent = location.host;
  if ("serviceWorker" in navigator && window.isSecureContext) {
    navigator.serviceWorker.register("/sw.js", {updateViaCache: "none"}).catch(() => {});
  }
  // Some home screen launchers reopen the page that was bookmarked.
  if (navigator.standalone || matchMedia("(display-mode: standalone)").matches) {
    location.replace(document.querySelector("#openPC").href);
  }
})();
