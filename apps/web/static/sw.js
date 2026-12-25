const CACHE = "praxis-shell-v43";
// Only public, versioned application files. Never cache pairing URLs, API
// responses, credentials, screen frames, or user files.
const ASSETS = [
  "/static/vendor/jsqr/jsQR.js?v=1",
  "/static/icons/square-half-fill.svg",
  "/static/icons/monitor.svg",
  "/static/icons/minus.svg",
  "/static/icons/grid-2x2.svg",
  "/static/icons/expand.svg",
  "/static/icons/chevron-down.svg",
  "/static/appearance.js?v=1", "/static/fonts/PraxisSans-Medium.ttf",
  "/static/fonts/PraxisSans-Bold.ttf", "/static/base.css?v=8", "/static/mobile.css?v=36", "/static/mobile.js?v=70",
  "/static/mail.js?v=3", "/static/mail.css?v=2",
  "/static/shortcuts.css?v=1", "/static/shortcuts.js?v=1",
  "/static/boot.js?v=13", "/static/haptics.js?v=16", "/static/pwa.js?v=7",
  "/static/icon-192.png?v=2", "/static/icon-512.png", "/static/favicon.ico?v=2",
  "/static/praxis-wordmark-black.png?v=1", "/static/praxis-wordmark-white.png?v=1",
  "/static/icons/arrow-left.svg",
  "/static/icons/arrow-left-right.svg",
  "/static/icons/arrow-right.svg",
  "/static/icons/camera.svg",
  "/static/icons/circle-dot.svg",
  "/static/icons/copy.svg",
  "/static/icons/gauge.svg",
  "/static/icons/keyboard.svg",
  "/static/icons/lock-keyhole.svg",
  "/static/icons/maximize.svg",
  "/static/icons/move-3d.svg",
  "/static/icons/panels-top-left.svg",
  "/static/icons/play.svg",
  "/static/icons/rectangle-horizontal.svg",
  "/static/icons/sliders-horizontal.svg",
  "/static/icons/terminal.svg",
  "/static/icons/volume-1.svg",
  "/static/icons/volume-2.svg",
  "/static/icons/volume-x.svg",
  "/static/praxis-trackpad-mark.png?v=2", "/static/offline.html?v=11", "/static/offline.js?v=3"
];
self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(CACHE).then((cache) => cache.addAll(ASSETS)));
});
self.addEventListener("activate", (event) => {
  event.waitUntil(caches.keys().then((keys) => Promise.all(
    keys.filter((key) => key.startsWith("praxis-shell-") && key !== CACHE).map((key) => caches.delete(key))
  )).then(() => self.clients.claim()));
});
// Share targets are local drafts. Never cache, log or forward a share to a recipient.
let draft = null;
async function receiveShare(request) {
  const open = id => Response.redirect(new URL("/mobile#share-" + id, self.location.origin), 303);
  const site = request.headers.get("Sec-Fetch-Site");
  if (site && !["none", "same-origin"].includes(site)) return open("invalid");
  if (Number(request.headers.get("Content-Length")) > 26 * 1024 * 1024) return open("large");
  try {
    const data = await request.formData();
    const files = data.getAll("files").filter(item => typeof item !== "string" && item.name);
    if (files.length > 1) return open("multiple");
    const file = files[0] || null;
    const parts = ["title", "text", "url"].map(name => data.get(name))
      .filter(item => typeof item === "string" && item.trim());
    const text = file ? "" : [...new Set(parts)].join("\n");
    if (!file && !text) return open("invalid");
    if (file?.size > 25 * 1024 * 1024 || new TextEncoder().encode(text).length > 65536) return open("large");
    const id = crypto.randomUUID();
    draft = {id, file, text, until: Date.now() + 90000};
    setTimeout(() => { if (draft?.id === id) draft = null; }, 90000);
    return open(id);
  } catch { return open("invalid"); }
}
self.addEventListener("message", event => {
  if (event.data?.type === "APPLY_UPDATE") return event.waitUntil(self.skipWaiting());
  if (event.data?.type !== "PICK_UP_SHARE" || !event.ports[0]) return;
  const client = new URL(event.source.url);
  if (client.origin !== self.location.origin || client.pathname !== "/mobile") return;
  if (!draft || draft.id !== event.data.id || Date.now() > draft.until) {
    event.ports[0].postMessage(null);
    return;
  }
  event.ports[0].postMessage({text: draft.text, file: draft.file});
  draft = null;
});
self.addEventListener("fetch", (event) => {
  if (event.request.method === "POST" && event.request.url === self.location.origin + "/share") {
    event.respondWith(receiveShare(event.request));
    return;
  }
  if (event.request.method !== "GET") return;
  const url = new URL(event.request.url);
  if (url.origin !== self.location.origin) return;
  if (event.request.mode === "navigate" && url.pathname === "/mobile" && !url.search) {
    // The shell never stores the mobile page. Retry an unreachable launch from
    // the document itself so it can recover independently of this worker.
    const recovery = () => caches.match("/static/offline.html?v=11");
    event.respondWith(fetch(event.request, { cache: "no-store" }).then(
      (response) => response.status >= 500 ? recovery() : response,
      recovery
    ));
    return;
  }
  if (!url.pathname.startsWith("/static/") || !ASSETS.includes(url.pathname + url.search)) return;
  event.respondWith(caches.match(event.request).then((cached) => cached || fetch(event.request)));
});
