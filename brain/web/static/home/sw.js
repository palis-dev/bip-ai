/* Service worker do app do Bip: a casca do app abre na hora (cache), os dados sempre vêm do notebook. */
const SHELL = "bip-casca-v3";
const ASSETS = ["/", "/static/home/app.css", "/static/home/face.js", "/static/home/app.js", "/static/home/visuals.js", "/static/home/visuals.css", "/manifest.webmanifest", "/icons/icon-192.png", "/icons/icon-512.png", "/apple-touch-icon.png"];

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(SHELL).then((c) => c.addAll(ASSETS)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (e) => {
  e.waitUntil(caches.keys().then((keys) => Promise.all(keys.filter((k) => k !== SHELL).map((k) => caches.delete(k)))).then(() => self.clients.claim()));
});

self.addEventListener("fetch", (e) => {
  const url = new URL(e.request.url);
  if (e.request.method !== "GET" || url.origin !== self.location.origin) return;
  if (url.pathname.startsWith("/api/") || url.pathname.startsWith("/painel") || url.pathname.endsWith(".crt") || url.pathname.endsWith(".mobileconfig")) return;
  // rede primeiro (código novo depois de uma mudança do Bip aparece na hora); sem rede, a casca em cache
  e.respondWith(
    fetch(e.request).then((r) => {
      if (r.ok && ASSETS.includes(url.pathname)) { const copy = r.clone(); caches.open(SHELL).then((c) => c.put(e.request, copy)); }
      return r;
    }).catch(() => caches.match(e.request, { ignoreSearch: true }).then((m) => m || caches.match("/")))  // o ?v= do endereço não importa sem rede
  );
});
