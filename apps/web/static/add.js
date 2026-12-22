(() => {
  "use strict";
  document.querySelector("#pcAddress").textContent = location.host;
  // Some home screen launchers reopen the page that was bookmarked.
  if (navigator.standalone || matchMedia("(display-mode: standalone)").matches) {
    location.replace(document.querySelector("#openPC").href);
  }
})();
