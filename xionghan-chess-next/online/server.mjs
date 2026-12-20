/**
 * 匈汉象棋联机后端。
 *
 * 用 HTTP 长轮询而不是 WebSocket：发布平台的代理对 upgrade 支持不确定，
 * 而象棋这类回合制对局对延迟不敏感，轮询足够且更稳。
 *
 * 规则校验复用与前端完全相同的内核（./core），服务端权威。
 *
 * 鉴权模型：建房/加入时服务端各自签发不可预测的座位 token；之后的
 * 状态查询、走子、认输都只认请求头 X-Seat-Token，由服务端反推座位与颜色，
 * 不再信任请求体里的 color。房码只是邀请码，泄漏房码本身不能代走或代认输。
 */

import http from 'node:http';
import { randomBytes, randomInt, timingSafeEqual } from 'node:crypto';
import { readFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { Game } from './core/game.js';
import { stateToDict } from './core/model.js';

const PORT = Number(process.env.PORT || 3000);
const HOST = process.env.HOST || '0.0.0.0';
const PUBLIC = path.join(path.dirname(fileURLToPath(import.meta.url)), 'public');
const CLOUD_CONFIG = path.join(path.dirname(fileURLToPath(import.meta.url)), 'cloud-config.json');
const ROOM_TTL = Number(process.env.ONLINE_ROOM_TTL_MS || 2 * 60 * 60 * 1000);
const POLL_TIMEOUT = Number(process.env.ONLINE_POLL_TIMEOUT_MS || 20000);
const MAX_ROOMS = Number(process.env.ONLINE_MAX_ROOMS || 2000);
const MAX_BODY_BYTES = 64 * 1024;
const CREATE_LIMIT_PER_MINUTE = Number(process.env.ONLINE_CREATE_LIMIT_PER_MINUTE || 30);
const ONLINE_ALLOWED_ORIGINS = (process.env.ONLINE_ALLOWED_ORIGINS || '')
  .split(',')
  .map((item) => item.trim())
  .filter(Boolean);
const LOCAL_ORIGIN_HOSTS = new Set(['localhost', '127.0.0.1', '[::1]', '::1']);
const CODE_ALPHABET = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789';
const CODE_LENGTH = 4;

// 把云服务配置注入页面：publicConfig 由服务端持有，前端不硬编码 endpoint
let cloudScript = '';
try {
  const cfg = JSON.parse(await readFile(CLOUD_CONFIG, 'utf8'));
  cloudScript = `<script>window.__CLOUD_CONFIG__ = ${JSON.stringify(cfg)};</script>`;
} catch {
  cloudScript = '';
}
const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.webmanifest': 'application/manifest+json',
};

const rooms = new Map();
const createWindow = new Map();

function makeCode() {
  for (let attempt = 0; attempt < 50; attempt += 1) {
    let code = '';
    for (let i = 0; i < CODE_LENGTH; i += 1) code += CODE_ALPHABET[randomInt(CODE_ALPHABET.length)];
    if (!rooms.has(code)) return code;
  }
  // 理论上 32^4 里碰撞 50 次几乎不可能；仍兜底成更长的不可预测码而不是时间戳。
  return `X${randomBytes(5).toString('hex').toUpperCase()}`;
}

function makeSeatToken() {
  return randomBytes(24).toString('base64url');
}

function tokenMatches(expected, provided) {
  if (typeof expected !== 'string' || typeof provided !== 'string' || !expected || !provided) return false;
  const left = Buffer.from(expected, 'utf8');
  const right = Buffer.from(provided, 'utf8');
  return left.length === right.length && timingSafeEqual(left, right);
}

function seatForToken(room, token) {
  if (tokenMatches(room.redToken, token)) return 'red';
  if (tokenMatches(room.blackToken, token)) return 'black';
  return null;
}

function snapshot(room) {
  const game = room.game;
  return {
    code: room.code,
    ply: game.state.history.length,
    turn: game.state.turn,
    finished: game.finished,
    winner: game.state.winner,
    draw: Boolean(game.state.draw),
    reason: game.state.resultReason,
    players: { red: Boolean(room.red), black: Boolean(room.black) },
    state: stateToDict(game.state),
  };
}

function waiters(room) {
  if (!room.waiters) room.waiters = new Set();
  return room.waiters;
}

function wakeAll(room) {
  if (!room.waiters) return;
  const pending = [...room.waiters];
  room.waiters.clear();
  for (const wake of pending) wake();
}

function notify(room) {
  wakeAll(room);
}

function createRoom(profileId) {
  const code = makeCode();
  let game;
  try {
    game = new Game(typeof profileId === 'string' && profileId ? profileId : 'desktop_complete', null, { initialMinutes: 0 });
  } catch (error) {
    const wrapped = new Error(String(error && error.message || error));
    wrapped.status = 400;
    wrapped.code = 'invalid-profile';
    throw wrapped;
  }
  game.state.clocksMs = { red: 0, black: 0 };
  const room = {
    code,
    game,
    red: null,
    black: null,
    redToken: null,
    blackToken: null,
    createdAt: Date.now(),
    lastActive: Date.now(),
    waiters: new Set(),
  };
  rooms.set(code, room);
  return room;
}

function cleanup() {
  const now = Date.now();
  for (const [code, room] of rooms) {
    if (now - room.lastActive > ROOM_TTL) {
      rooms.delete(code);
      wakeAll(room);
    }
  }
  for (const [key, entries] of createWindow) {
    const fresh = entries.filter((stamp) => now - stamp < 60 * 1000);
    if (fresh.length) createWindow.set(key, fresh);
    else createWindow.delete(key);
  }
}

function clientIp(req) {
  return String(req.socket && req.socket.remoteAddress || 'unknown');
}

function allowCreate(req) {
  const key = clientIp(req);
  const now = Date.now();
  const entries = (createWindow.get(key) || []).filter((stamp) => now - stamp < 60 * 1000);
  if (entries.length >= CREATE_LIMIT_PER_MINUTE) {
    createWindow.set(key, entries);
    return false;
  }
  entries.push(now);
  createWindow.set(key, entries);
  return true;
}

function isAllowedOrigin(req) {
  const origin = req.headers.origin;
  if (!origin) return true;
  if (ONLINE_ALLOWED_ORIGINS.length) return ONLINE_ALLOWED_ORIGINS.includes(origin);
  try {
    const parsed = new URL(origin);
    const host = String(req.headers.host || '');
    if (parsed.host === host) return true;
    return LOCAL_ORIGIN_HOSTS.has(parsed.hostname);
  } catch {
    return false;
  }
}

function corsHeaders(req) {
  const origin = req.headers.origin;
  if (!origin || !isAllowedOrigin(req)) return {};
  return {
    'access-control-allow-origin': origin,
    'access-control-allow-headers': 'content-type, x-seat-token',
    'access-control-allow-methods': 'GET,POST,OPTIONS',
    vary: 'Origin',
  };
}

function json(res, status, body, req = null) {
  const payload = JSON.stringify(body);
  res.writeHead(status, {
    'content-type': 'application/json; charset=utf-8',
    'cache-control': 'no-store',
    'x-content-type-options': 'nosniff',
    'referrer-policy': 'no-referrer',
    'content-length': Buffer.byteLength(payload),
    ...(req ? corsHeaders(req) : {}),
  });
  res.end(payload);
}

function headerToken(req) {
  const raw = req.headers['x-seat-token'];
  return typeof raw === 'string' ? raw.trim() : '';
}

function requireSeat(req, res, room, allowed = ['red', 'black']) {
  const color = seatForToken(room, headerToken(req));
  if (!color || !allowed.includes(color)) {
    json(res, 401, { error: 'unauthorized' }, req);
    return null;
  }
  return color;
}

async function readBody(req) {
  const chunks = [];
  let size = 0;
  for await (const chunk of req) {
    size += chunk.length;
    if (size > MAX_BODY_BYTES) {
      const error = new Error('body too large');
      error.status = 413;
      error.code = 'body-too-large';
      throw error;
    }
    chunks.push(chunk);
  }
  if (!chunks.length) return {};
  let parsed;
  try {
    parsed = JSON.parse(Buffer.concat(chunks).toString('utf8'));
  } catch {
    const error = new Error('invalid json');
    error.status = 400;
    error.code = 'invalid-json';
    throw error;
  }
  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
    const error = new Error('invalid body');
    error.status = 400;
    error.code = 'invalid-body';
    throw error;
  }
  return parsed;
}

function roomCode(value) {
  return String(value || '').trim().toUpperCase();
}

function validPoint(point) {
  return point && typeof point === 'object'
    && Number.isInteger(point.row) && Number.isInteger(point.col);
}

function validMovePayload(move) {
  if (!move || typeof move !== 'object' || !validPoint(move.from) || !validPoint(move.to)) {
    const error = new Error('invalid move payload');
    error.status = 400;
    error.code = 'illegal-move';
    throw error;
  }
  const promotion = move.promotion == null ? null : String(move.promotion);
  return { source: move.from, target: move.to, promotion };
}

const server = http.createServer(async (req, res) => {
  let url;
  try {
    url = new URL(req.url || '/', `http://${req.headers.host || 'localhost'}`);
  } catch {
    json(res, 400, { error: 'bad-request' }, req);
    return;
  }
  const pathname = url.pathname;

  if (req.method === 'OPTIONS') {
    if (req.headers.origin && !isAllowedOrigin(req)) {
      json(res, 403, { error: 'origin-not-allowed' }, req);
      return;
    }
    res.writeHead(204, {
      ...corsHeaders(req),
      'x-content-type-options': 'nosniff',
      'cache-control': 'no-store',
    });
    res.end();
    return;
  }

  try {
    if (pathname === '/healthz') {
      res.writeHead(200, { 'content-type': 'text/plain; charset=utf-8', 'x-content-type-options': 'nosniff' });
      res.end('ok');
      return;
    }

    if (pathname === '/health' || pathname === '/api/health') {
      const waiting = [...rooms.values()].reduce((total, room) => total + waiters(room).size, 0);
      json(res, 200, { ok: true, service: 'xionghan-online', rooms: rooms.size, waiters: waiting, uptime: Math.round(process.uptime()) }, req);
      return;
    }

    if (pathname === '/api/room' && req.method === 'POST') {
      const body = await readBody(req);
      if (!allowCreate(req)) { json(res, 429, { error: 'rate-limited' }, req); return; }
      if (rooms.size >= MAX_ROOMS) { json(res, 503, { error: 'server-busy' }, req); return; }
      const room = createRoom(body.profileId);
      room.red = typeof body.clientId === 'string' && body.clientId.trim() ? body.clientId.trim().slice(0, 24) : 'red';
      room.redToken = makeSeatToken();
      json(res, 200, { code: room.code, color: 'red', seatToken: room.redToken, ...snapshot(room) }, req);
      return;
    }

    if (pathname === '/api/join' && req.method === 'POST') {
      const body = await readBody(req);
      const room = rooms.get(roomCode(body.code));
      if (!room) { json(res, 404, { error: 'room-not-found' }, req); return; }
      if (room.black) { json(res, 409, { error: 'room-full' }, req); return; }
      room.black = typeof body.clientId === 'string' && body.clientId.trim() ? body.clientId.trim().slice(0, 24) : 'black';
      room.blackToken = makeSeatToken();
      room.lastActive = Date.now();
      notify(room);
      json(res, 200, { code: room.code, color: 'black', seatToken: room.blackToken, ...snapshot(room) }, req);
      return;
    }

    if (pathname === '/api/state' && req.method === 'GET') {
      const code = roomCode(url.searchParams.get('code'));
      const since = Number(url.searchParams.get('since') || -1);
      const room = rooms.get(code);
      if (!room) { json(res, 404, { error: 'room-not-found' }, req); return; }
      if (!requireSeat(req, res, room)) return;
      room.lastActive = Date.now();
      if (room.game.state.history.length === since) {
        await new Promise((resolve) => {
          let settled = false;
          const wake = () => {
            if (settled) return;
            settled = true;
            clearTimeout(timer);
            waiters(room).delete(wake);
            resolve();
          };
          const timer = setTimeout(wake, POLL_TIMEOUT);
          waiters(room).add(wake);
        });
        if (!rooms.has(code)) { json(res, 410, { error: 'room-closed' }, req); return; }
      }
      json(res, 200, snapshot(room), req);
      return;
    }

    if (pathname === '/api/move' && req.method === 'POST') {
      const body = await readBody(req);
      const room = rooms.get(roomCode(body.code));
      if (!room) { json(res, 404, { error: 'room-not-found' }, req); return; }
      const color = requireSeat(req, res, room);
      if (!color) return;
      if (room.game.finished) { json(res, 409, { error: 'game-over' }, req); return; }
      if (room.game.state.turn !== color) { json(res, 409, { error: 'not-your-turn' }, req); return; }
      const move = validMovePayload(body.move);
      try {
        room.game.move(move);
      } catch (error) {
        json(res, 400, { error: 'illegal-move', detail: String(error && error.message || error) }, req);
        return;
      }
      room.lastActive = Date.now();
      notify(room);
      json(res, 200, snapshot(room), req);
      return;
    }

    if (pathname === '/api/resign' && req.method === 'POST') {
      const body = await readBody(req);
      const room = rooms.get(roomCode(body.code));
      if (!room) { json(res, 404, { error: 'room-not-found' }, req); return; }
      const color = requireSeat(req, res, room);
      if (!color) return;
      if (!room.game.finished) room.game.resign(color);
      room.lastActive = Date.now();
      notify(room);
      json(res, 200, snapshot(room), req);
      return;
    }

    // 静态资源：单文件应用 + 脱敏记录页
    if (req.method === 'GET' || req.method === 'HEAD') {
      const target = pathname === '/' ? '/index.html' : pathname;
      let rel;
      try {
        rel = path.normalize(decodeURIComponent(target)).replace(/^([/\\])+/, '');
      } catch {
        json(res, 400, { error: 'bad-request' }, req);
        return;
      }
      const file = path.resolve(PUBLIC, rel);
      if (!file.startsWith(PUBLIC + path.sep)) { json(res, 403, { error: 'forbidden' }, req); return; }
      try {
        let body = await readFile(file);
        if (cloudScript && rel.endsWith('index.html')) {
          const html = body.toString('utf8').replace('</head>', `${cloudScript}</head>`);
          body = Buffer.from(html, 'utf8');
        }
        res.writeHead(200, {
          'content-type': MIME[path.extname(file)] || 'application/octet-stream',
          'cache-control': 'no-cache',
          'x-content-type-options': 'nosniff',
          'referrer-policy': 'no-referrer',
          'content-length': body.length,
        });
        res.end(req.method === 'HEAD' ? undefined : body);
        return;
      } catch {
        json(res, 404, { error: 'not-found' }, req);
        return;
      }
    }

    json(res, 404, { error: 'not-found' }, req);
  } catch (error) {
    const status = Number(error && error.status) || 500;
    const code = status === 500 ? 'server-error' : (error && error.code) || 'bad-request';
    json(res, status, { error: code, detail: status === 500 ? undefined : String(error && error.message || error) }, req);
  }
});

function fatal(error, label) {
  console.error(`[fatal] ${label}`, error && error.stack || error);
  server.close(() => process.exit(1));
  setTimeout(() => process.exit(1), 1000).unref();
}

process.on('uncaughtException', (error) => fatal(error, 'uncaught'));
process.on('unhandledRejection', (error) => fatal(error, 'rejection'));

server.on('error', (error) => {
  console.error('[fatal] listen failed', error && error.message || error);
  process.exit(1);
});

const cleanupTimer = setInterval(cleanup, 10 * 60 * 1000);
cleanupTimer.unref?.();

function shutdown() {
  clearInterval(cleanupTimer);
  for (const room of rooms.values()) wakeAll(room);
  server.close(() => process.exit(0));
  setTimeout(() => process.exit(0), 1000).unref();
}
process.on('SIGTERM', shutdown);
process.on('SIGINT', shutdown);

server.listen(PORT, HOST, () => {
  const info = server.address();
  console.log(`xionghan-online pid=${process.pid} listening on ${info && info.address}:${info && info.port} public=${PUBLIC}`);
});