/* 在 Node 里用最小 Cache API / fetch 替身实跑 webapp/sw.js，验证缓存策略。 */
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const ORIGIN = 'https://chess.example.test';
const source = fs.readFileSync(path.join(ROOT, 'webapp', 'sw.js'), 'utf8');

const normalize = (input) => new URL(typeof input === 'string' ? input : input.url, ORIGIN).href;

let fetchCalls = 0;
let fetchImpl = async (input) => {
  fetchCalls += 1;
  return new Response(`precache:${normalize(input)}`, { status: 200 });
};

function createCaches() {
  const stores = new Map();
  return {
    stores,
    api: {
      async open(name) {
        if (!stores.has(name)) stores.set(name, new Map());
        const store = stores.get(name);
        return {
          async addAll(urls) {
            for (const item of urls) {
              const key = normalize(item);
              const response = await fetchImpl({ url: key });
              store.set(key, response);
            }
          },
          async put(request, response) {
            store.set(normalize(request), response);
          },
          async match(request) {
            const hit = store.get(normalize(request));
            return hit ? hit.clone() : undefined;
          },
        };
      },
      async keys() {
        return [...stores.keys()];
      },
      async delete(name) {
        return stores.delete(name);
      },
    },
  };
}

const fake = createCaches();
const listeners = {};
const self = {
  location: { origin: ORIGIN },
  addEventListener(name, fn) { listeners[name] = fn; },
  skipWaiting: async () => {},
  clients: { claim: async () => {} },
};
const context = vm.createContext({
  self,
  caches: fake.api,
  fetch: (input) => fetchImpl(input),
  URL,
  Response,
  Headers,
  Promise,
  console,
});
vm.runInContext(source, context, { filename: 'sw.js' });

// 触发 install：预缓存全部 ASSETS 后 skipWaiting。
let installPromise;
listeners.install({ waitUntil: (p) => { installPromise = p; } });
await installPromise;

async function dispatch(request) {
  let responded = null;
  listeners.fetch({ request, respondWith: (promise) => { responded = promise; } });
  return responded ? await responded : null;
}

const makeRequest = (url, { mode = 'cors', headers = new Headers() } = {}) => ({
  url: new URL(url, ORIGIN).href,
  method: 'GET',
  mode,
  headers,
});

const cacheName = vm.runInContext('CACHE', context);
const assets = vm.runInContext('ASSETS', context);
const precached = [...fake.stores.get(cacheName).keys()];

fetchCalls = 0;
const apiResponse = await dispatch(makeRequest('/api/state?code=a&since=1'));
const apiBypassed = apiResponse === null;

const rangeResponse = await dispatch(
  makeRequest('/js/ui/app.js', { headers: new Headers({ Range: 'bytes=0-10' }) }),
);
const rangeBypassed = rangeResponse === null;

const crossOriginResponse = await dispatch(makeRequest('https://other.example/x.js'));
const crossOriginBypassed = crossOriginResponse === null;

const apiFetchCalls = fetchCalls;

fetchImpl = async (input) => {
  fetchCalls += 1;
  return new Response(`fresh:${new URL(normalize(input)).pathname}`, { status: 200 });
};
const freshNavigation = await dispatch(makeRequest('/', { mode: 'navigate' }));
const navigationFresh = (await freshNavigation.text()) === 'fresh:/';

fetchImpl = async (input) => {
  fetchCalls += 1;
  return new Response('fresh-app', { status: 200 });
};
const cachedStatic = await dispatch(makeRequest('/js/ui/app.js'));
const staticServedCached = (await cachedStatic.text()).startsWith('precache:');
await new Promise((resolve) => setTimeout(resolve, 0));

fetchImpl = async () => {
  fetchCalls += 1;
  throw new Error('offline');
};
const revalidatedStatic = await dispatch(makeRequest('/js/ui/app.js'));
const staticRevalidated = (await revalidatedStatic.text()) === 'fresh-app';
const navigationFallback = await dispatch(makeRequest('/deep/link', { mode: 'navigate' }));
const navigationOfflineFallback = (await navigationFallback.text()).startsWith('precache:');

fake.stores.set('xh-web-v1', new Map());
fake.stores.set('other-cache', new Map());
let activatePromise;
listeners.activate({ waitUntil: (p) => { activatePromise = p; } });
await activatePromise;
const oldCacheDeleted = !fake.stores.has('xh-web-v1');
const unrelatedCacheKept = fake.stores.has('other-cache');
const currentCacheKept = fake.stores.has(cacheName);

process.stdout.write(`${JSON.stringify({
  cacheName,
  assets,
  precached,
  apiBypassed,
  apiFetchCalls,
  rangeBypassed,
  crossOriginBypassed,
  navigationFresh,
  staticServedCached,
  staticRevalidated,
  navigationOfflineFallback,
  oldCacheDeleted,
  unrelatedCacheKept,
  currentCacheKept,
})}\n`);