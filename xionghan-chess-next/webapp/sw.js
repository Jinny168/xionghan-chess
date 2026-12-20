/* 离线缓存：页面/入口网络优先，静态资源缓存优先并后台刷新；API 永不经过 SW。
 *
 * 约束（由 tests/test_webapp_service_worker.py 锁定）：
 * - CACHE 必须等于 `xh-web-<__version__>`，每次发版自动换缓存桶；activate 清理旧桶。
 * - ASSETS 必须覆盖 webapp/js 下全部模块，漏一个就会首装离线缺模块。
 * - /api 请求不调用 respondWith，完全交给浏览器直接访问网络（避免旧快照被钉死）。
 */
const CACHE = 'xh-web-2.4.0';
const ASSETS = [
  './',
  './index.html',
  './manifest.webmanifest',
  './favicon.svg',
  './css/app.css',
  './js/ai-worker.js',
  './js/i18n.js',
  './js/net.js',
  './js/core/ai.js',
  './js/core/game.js',
  './js/core/model.js',
  './js/core/movegen.js',
  './js/core/profiles.js',
  './js/core/rules.js',
  './js/data/puzzle_explanations.js',
  './js/data/puzzles.js',
  './js/ui/app.js',
  './js/ui/board.js',
  './js/ui/cloud.js',
  './js/ui/daily.js',
  './js/ui/puzzle_explanation.js',
  './js/ui/remote-options.js',
  './js/ui/sound.js',
  './js/ui/star_hints.js',
  './js/ui/training_progress.js',
];

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(CACHE)
      .then((cache) => cache.addAll(ASSETS))
      .then(() => self.skipWaiting()),
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(
        keys
          .filter((key) => key.startsWith('xh-web-') && key !== CACHE)
          .map((key) => caches.delete(key)),
      ))
      .then(() => self.clients.claim()),
  );
});

function isCacheable(response) {
  return Boolean(response && response.ok && !response.redirected);
}

function isHtmlRequest(request, url) {
  return request.mode === 'navigate' || url.pathname === '/' || url.pathname.endsWith('.html');
}

async function networkFirst(request) {
  const cache = await caches.open(CACHE);
  try {
    const response = await fetch(request);
    if (isCacheable(response)) cache.put(request, response.clone()).catch(() => {});
    return response;
  } catch (error) {
    const cached = (await cache.match(request)) || (await cache.match('./index.html'));
    if (cached) return cached;
    throw error;
  }
}

async function staleWhileRevalidate(request) {
  const cache = await caches.open(CACHE);
  const cached = await cache.match(request);
  const network = fetch(request).then((response) => {
    if (isCacheable(response)) cache.put(request, response.clone()).catch(() => {});
    return response;
  });
  if (cached) {
    network.catch(() => {});
    return cached;
  }
  return network;
}

self.addEventListener('fetch', (event) => {
  const { request } = event;
  if (request.method !== 'GET') return;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;
  if (url.pathname === '/api' || url.pathname.startsWith('/api/')) return;
  if (request.headers && typeof request.headers.has === 'function' && request.headers.has('range')) return;
  if (isHtmlRequest(request, url)) {
    event.respondWith(networkFirst(request));
    return;
  }
  event.respondWith(staleWhileRevalidate(request));
});
