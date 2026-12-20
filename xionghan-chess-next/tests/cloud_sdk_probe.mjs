// 云同步 SDK 失败可重试探针：不联网、不碰真实 DOM，只验证 `loadSdk` 的失败缓存是否复位。
// 由 tests/test_webapp_cloud_sdk_retry.py 用 node 执行并断言输出。
const appended = [];
let mode = 'fail';

globalThis.window = {
  __CLOUD_CONFIG__: { endpoint: 'https://example.invalid', publishableKey: 'test-key', oauthRelayBaseUrl: '' },
};
globalThis.document = {
  createElement(tag) {
    return {
      tag,
      src: '',
      async: false,
      onload: null,
      onerror: null,
      removed: false,
      remove() { this.removed = true; },
    };
  },
  head: {
    append(script) {
      appended.push(script);
      if (mode === 'fail') {
        script.onerror?.();
      } else {
        globalThis.window.WorkBuddyCloud = {
          createWorkBuddyCloud: (cfg) => ({ kind: 'stub-cloud', cfg }),
        };
        script.onload?.();
      }
    },
  },
};

const cloud = await import('../webapp/js/ui/cloud.js');

let firstError = null;
try {
  await cloud.getCloud();
} catch (error) {
  firstError = error.message;
}

mode = 'ok';
let secondError = null;
let second = null;
try {
  second = await cloud.getCloud();
} catch (error) {
  secondError = error.message;
}

const result = {
  firstError,
  secondError,
  secondKind: second?.kind ?? null,
  attempts: appended.length,
  firstRemoved: appended[0]?.removed ?? false,
};
console.log(JSON.stringify(result));
if (firstError !== 'sdk-load-failed' || secondError !== null || result.secondKind !== 'stub-cloud') process.exit(2);
if (appended.length !== 2 || !result.firstRemoved) process.exit(3);