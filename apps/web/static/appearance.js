(() => {
  const key = "praxis.appearance";
  const systemDark = matchMedia("(prefers-color-scheme: dark)");
  let choice;
  try { choice = localStorage.getItem(key); } catch { /* Use system colors. */ }
  const apply = () => {
    const mode = ["light", "dark", "contrast"].includes(choice)
      ? choice : systemDark.matches ? "dark" : "light";
    document.documentElement.dataset.appearance = mode;
    document.querySelectorAll("[data-appearance-picker]").forEach((el) => { el.value = mode; });
    document.querySelectorAll('source[srcset*="praxis-wordmark-white"]').forEach((el) => {
      el.media = mode === "dark" ? "all" : "not all";
    });
    document.querySelector('meta[name="theme-color"]')?.setAttribute("content", mode === "dark" ? "#000000" : "#ffffff");
  };
  apply();
  systemDark.addEventListener?.("change", apply);
  document.addEventListener("DOMContentLoaded", () => {
    apply();
    for (const picker of document.querySelectorAll("[data-appearance-picker]")) {
      picker.addEventListener("change", () => {
        choice = picker.value;
        apply();
        try { localStorage.setItem(key, choice); } catch { /* Keep the session setting. */ }
      });
    }
  });
  window.addEventListener("storage", (event) => {
    if (event.key === key) { choice = event.newValue; apply(); }
  });
})();
