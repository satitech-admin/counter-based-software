self.addEventListener('install', event => event.waitUntil(
  caches.open('sai-mart-shell-v1').then(cache => cache.addAll(['/app.css','/app.js','/icon.png','/manifest.webmanifest']))
));
self.addEventListener('fetch', event => {
  const url = new URL(event.request.url);
  if (url.origin !== self.location.origin || event.request.method !== 'GET') return;
  if (['/app.css','/app.js','/icon.png','/manifest.webmanifest'].includes(url.pathname)) {
    event.respondWith(fetch(event.request).catch(() => caches.match(event.request)));
  }
});
