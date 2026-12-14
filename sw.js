// Guarda só a tela do app. Comandos e estado da máquina (/state, /code, POST) NUNCA passam pelo cache.
const CACHE = 'mach3-v8';
// caminhos relativos: funciona na raiz (server.py) e em subpasta (GitHub Pages)
const SHELL = ['./', 'manifest.webmanifest', 'icon-192.png', 'icon-512.png'].map(p => new URL(p, self.location).pathname);

self.addEventListener('install', e => {
  e.waitUntil(caches.open(CACHE).then(c => c.addAll(SHELL)).then(() => self.skipWaiting()));
});
self.addEventListener('activate', e => {
  e.waitUntil(caches.keys()
    .then(ks => Promise.all(ks.filter(k => k.startsWith('mach3-') && k !== CACHE).map(k => caches.delete(k))))
    .then(() => self.clients.claim()));
});
// rede primeiro (pega sempre a versão nova do PC); cache só se o PC não responder
self.addEventListener('fetch', e => {
  const u = new URL(e.request.url);
  if (e.request.method !== 'GET' || u.origin !== location.origin || !SHELL.includes(u.pathname)) return;
  e.respondWith((async () => {
    const c = await caches.open(CACHE);
    try {
      const r = await fetch(e.request, { signal: AbortSignal.timeout(3000) });
      if (r.ok) await c.put(u.pathname, r.clone());
      return r;
    } catch (err) {
      return (await c.match(u.pathname)) || Response.error();
    }
  })());
});
