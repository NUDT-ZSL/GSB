/**
 * 本地一体化服务（同一 Node 进程、四个来源）：
 *   静态来源  : http://127.0.0.1:8080  前端构建产物
 *   瓦片来源  : http://127.0.0.1:8081  按 tileIndex 提供楼层图层瓦片
 *   字体来源  : http://127.0.0.1:8082  按语种/字重提供字体分片
 *   状态来源  : http://127.0.0.1:8083  维保状态与故障记录 JSON
 *
 * 所有响应经统一出口记录 wireBytes（压缩后实际出网字节），
 * 验收脚本以这些记录判定首屏字节、分片字节与平移重复取得比例。
 */
import { createServer, type IncomingMessage, type Server, type ServerResponse } from 'node:http';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { readFileSync, existsSync } from 'node:fs';
import { mimeOf, respond, safeJoin, type AccessRecord } from './http-util.js';

const here = dirname(fileURLToPath(import.meta.url));
export const ROOT = resolve(here, '..');
export const DIST_DIR = resolve(ROOT, 'dist');
export const DATA_DIR = resolve(ROOT, 'generated/data');
export const FONT_DIR = resolve(ROOT, 'generated/fonts');

export const ORIGINS = {
  static: 'http://127.0.0.1:8080',
  tiles: 'http://127.0.0.1:8081',
  fonts: 'http://127.0.0.1:8082',
  status: 'http://127.0.0.1:8083',
};

export class AccessLog {
  private records: AccessRecord[] = [];

  add(rec: Omit<AccessRecord, 'ts'>) {
    this.records.push({ ...rec, ts: Date.now() });
  }

  snapshot(): AccessRecord[] {
    return [...this.records];
  }

  clear() {
    this.records = [];
  }
}

export const accessLog = new AccessLog();

function phaseOf(req: IncomingMessage): string {
  try {
    const url = new URL(req.url ?? '/', 'http://x');
    return url.searchParams.get('_phase') ?? 'general';
  } catch {
    return 'general';
  }
}

function handleCorsPreflight(req: IncomingMessage, res: ServerResponse): boolean {
  if (req.method !== 'OPTIONS') return false;
  res.writeHead(204, {
    'Access-Control-Allow-Origin': '*',
    'Access-Control-Allow-Methods': 'GET,OPTIONS',
    'Access-Control-Allow-Headers': 'content-type',
    'Access-Control-Max-Age': '86400',
  });
  res.end();
  return true;
}

function notFound(res: ServerResponse, req: IncomingMessage, origin: string, kind: AccessRecord['kind']) {
  respond({
    res, req, status: 404, body: Buffer.from('not found'), contentType: 'text/plain; charset=utf-8',
    record: (r) => accessLog.add(r), origin, kind, phase: phaseOf(req),
  });
}

function scaleOf(req: IncomingMessage): string {
  const url = new URL(req.url ?? '/', 'http://x');
  return url.searchParams.get('scale') === 'scale3x' ? 'scale3x' : 'base';
}

function handleStatic(req: IncomingMessage, res: ServerResponse) {
  if (req.url === '/__access' && req.method === 'POST') {
    accessLog.clear();
    res.writeHead(204, { 'Access-Control-Allow-Origin': '*' });
    res.end();
    return;
  }
  if (req.url === '/__access') {
    respond({
      res, req, status: 200,
      body: Buffer.from(JSON.stringify(accessLog.snapshot())),
      contentType: 'application/json; charset=utf-8',
      record: (r) => accessLog.add(r), origin: ORIGINS.static, kind: 'other', phase: phaseOf(req),
    });
    return;
  }
  const file = safeJoin(DIST_DIR, req.url ?? '/');
  if (!file) return notFound(res, req, ORIGINS.static, 'static');
  respond({
    res, req, status: 200, body: readFileSync(file),
    contentType: mimeOf(file), filePath: file,
    record: (r) => accessLog.add(r), origin: ORIGINS.static, kind: 'static', phase: phaseOf(req),
  });
}

function handleTiles(req: IncomingMessage, res: ServerResponse) {
  const pathname = (req.url ?? '/').split('?')[0];
  const match = /^\/tiles\/tile-(\d+)\.json$/.exec(pathname);
  if (!match) return notFound(res, req, ORIGINS.tiles, 'tile');
  const scale = scaleOf(req);
  const file = resolve(DATA_DIR, scale, `tile-${match[1]}.json`);
  if (!existsSync(file)) return notFound(res, req, ORIGINS.tiles, 'tile');
  respond({
    res, req, status: 200, body: readFileSync(file),
    contentType: 'application/json; charset=utf-8', filePath: file, immutable: true,
    record: (r) => accessLog.add(r), origin: ORIGINS.tiles, kind: 'tile', phase: phaseOf(req),
  });
}

function handleFonts(req: IncomingMessage, res: ServerResponse) {
  const pathname = (req.url ?? '/').split('?')[0];
  const match = /^\/fonts\/((?:zh|en)-(?:regular|bold))\.woff2$/.exec(pathname);
  if (!match) return notFound(res, req, ORIGINS.fonts, 'font');
  const file = resolve(FONT_DIR, `${match[1]}.woff2`);
  if (!existsSync(file)) return notFound(res, req, ORIGINS.fonts, 'font');
  // woff2 本身已压缩，不再 gzip；wireBytes 即分片真实字节。
  respond({
    res, req, status: 200, body: readFileSync(file),
    contentType: 'font/woff2', filePath: file, immutable: true,
    record: (r) => accessLog.add(r), origin: ORIGINS.fonts, kind: 'font', phase: phaseOf(req),
  });
}

function handleStatus(req: IncomingMessage, res: ServerResponse) {
  const url = new URL(req.url ?? '/', 'http://x');
  const scale = url.searchParams.get('scale') === 'scale3x' ? 'scale3x' : 'base';
  const dir = resolve(DATA_DIR, scale);

  if (url.pathname === '/status/manifest.json') {
    const file = resolve(dir, 'manifest.json');
    return respond({
      res, req, status: 200, body: readFileSync(file),
      contentType: 'application/json; charset=utf-8', filePath: file,
      record: (r) => accessLog.add(r), origin: ORIGINS.status, kind: 'manifest', phase: phaseOf(req),
    });
  }

  const shard = /^\/status\/shard\/(.+)\.json$/.exec(url.pathname);
  if (shard) {
    const file = resolve(dir, `status-${shard[1]}.json`);
    if (!existsSync(file)) return notFound(res, req, ORIGINS.status, 'status');
    return respond({
      res, req, status: 200, body: readFileSync(file),
      contentType: 'application/json; charset=utf-8', filePath: file, immutable: true,
      record: (r) => accessLog.add(r), origin: ORIGINS.status, kind: 'status', phase: phaseOf(req),
    });
  }

  const summary = /^\/status\/summary\/(.+)\.json$/.exec(url.pathname);
  if (summary) {
    const file = resolve(dir, `summary-${summary[1]}.json`);
    if (!existsSync(file)) return notFound(res, req, ORIGINS.status, 'status');
    return respond({
      res, req, status: 200, body: readFileSync(file),
      contentType: 'application/json; charset=utf-8', filePath: file,
      record: (r) => accessLog.add(r), origin: ORIGINS.status, kind: 'status', phase: phaseOf(req),
    });
  }

  notFound(res, req, ORIGINS.status, 'status');
}

export interface StartedServers {
  servers: Server[];
  close: () => Promise<void>;
}

export function startServers(): StartedServers {
  const handlers: Array<[number, (req: IncomingMessage, res: ServerResponse) => void, string]> = [
    [8080, handleStatic, ORIGINS.static],
    [8081, handleTiles, ORIGINS.tiles],
    [8082, handleFonts, ORIGINS.fonts],
    [8083, handleStatus, ORIGINS.status],
  ];
  const servers = handlers.map(([port, handler]) => {
    const server = createServer((req, res) => {
      try {
        if (handleCorsPreflight(req, res)) return;
        handler(req, res);
      } catch (err) {
        res.writeHead(500);
        res.end(String(err));
      }
    });
    server.listen(port, '127.0.0.1');
    return server;
  });
  return {
    servers,
    close: async () => {
      await Promise.all(servers.map((s) => new Promise<void>((r) => s.close(() => r()))));
    },
  };
}

if (process.argv[1] && fileURLToPath(import.meta.url) === process.argv[1]) {
  startServers();
  console.log('servers listening:', Object.entries(ORIGINS).map(([k, v]) => `${k}=${v}`).join(' '));
}
