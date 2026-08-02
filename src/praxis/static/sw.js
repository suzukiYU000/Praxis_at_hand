const CACHE = "praxis-shell-v13";
const ASSETS = [
  "/static/base.css", "/static/mobile.css", "/static/mobile.js", "/static/haptics.js",
  "/static/icon-192.png", "/static/icon-512.png", "/static/favicon.ico",
  "/static/praxis-wordmark-black.png", "/static/praxis-wordmark-white.png",
  "/static/praxis-trackpad-mark.png"
];
self.addEventListener("install", (event) => event.waitUntil(caches.open(CACHE).then((cache) => cache.addAll(ASSETS))));
self.addEventListener("activate", (event) => event.waitUntil(caches.keys().then((keys) => Promise.all(keys.filter((key) => key !== CACHE).map((key) => caches.delete(key))))));
self.addEventListener("fetch", (event) => {
  if (event.request.method !== "GET") return;
  const url = new URL(event.request.url);
  if (url.origin !== self.location.origin || !url.pathname.startsWith("/static/")) return;
  event.respondWith(caches.match(event.request).then((cached) => cached || fetch(event.request)));
});
