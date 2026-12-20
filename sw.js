const CACHE = 'bridges-v7';
const SHELL = ['./', 'index.html', 'bg.webp', 'manifest.webmanifest', 'icon-192.png', 'icon-512.png'];

self.addEventListener('install', e => e.waitUntil(
  caches.open(CACHE)
    .then(c => Promise.all(SHELL.map(u => c.add(u).catch(() => null))))
    .then(() => self.skipWaiting())
));

self.addEventListener('activate', e => e.waitUntil(
  caches.keys()
    .then(k => Promise.all(k.filter(x => x !== CACHE).map(x => caches.delete(x))))
    .then(() => self.clients.claim())
));

const keyOf = u => new Request(u.origin + u.pathname);

self.addEventListener('fetch', e => {
  const req = e.request;
  if (req.method !== 'GET') return;

  const url = new URL(req.url);
  if (url.origin !== location.origin) return;

  // Усі JSON-файли, папка /data/, навігація та сам sw.js завжди беруться зі свіжої мережі
  const net = req.mode === 'navigate'
    || url.pathname.endsWith('.json')
    || url.pathname.includes('/data/')
    || url.pathname.endsWith('/sw.js');

  const store = res => {
    if (res.ok) {
      const c = res.clone();
      caches.open(CACHE).then(x => x.put(keyOf(url), c));
    }
    return res;
  };

  e.respondWith(
    net
      ? fetch(req, { cache: 'no-store' }).then(store).catch(() => caches.match(keyOf(url)).then(r => r || caches.match('index.html')))
      : caches.match(keyOf(url)).then(r => r || fetch(req).then(store))
  );
});
