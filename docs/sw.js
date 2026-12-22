// CACHE is stamped by tools/build_pwa.py from the content of docs/. Do not edit by hand.
const CACHE = "fiszki-8ba274bbb7b9";
const FILES = ["./", "app.css", "app.js", "manifest.webmanifest", "data/fiszki.json", "data/ksiazka_cytaty.json", "data/czytania.json", "icons/icon-180.png", "icons/icon-192.png", "icons/icon-512.png"];

self.addEventListener("install", function (e) {
  e.waitUntil(caches.open(CACHE).then(function (c) {
    return c.addAll(FILES.map(function (f) { return new Request(f, { cache: "reload" }); }));
  }).then(function () { return self.skipWaiting(); }));
});
self.addEventListener("activate", function (e) {
  e.waitUntil(caches.keys().then(function (keys) {
    return Promise.all(keys.filter(function (k) { return k.startsWith("fiszki-") && k !== CACHE; }).map(function (k) { return caches.delete(k); }));
  }).then(function () { return self.clients.claim(); }));
});
self.addEventListener("fetch", function (e) {
  if (e.request.method !== "GET" || new URL(e.request.url).origin !== location.origin) return;
  const key = e.request.mode === "navigate" ? "./" : e.request;
  e.respondWith(caches.open(CACHE).then(function (c) { return c.match(key); }).then(function (hit) { return hit || fetch(e.request); }));
});
