import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { existsSync } from 'node:fs';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..');
const DATA = join(ROOT, 'data', 'inspection');

async function load(batch, kind) {
  return JSON.parse(await readFile(join(DATA, batch, `${kind}.json`), 'utf8'));
}

test('原始批规模为 84 规则 / 72 设备且 ID 唯一', async () => {
  const rules = await load('original', 'rules');
  const devices = await load('original', 'devices');
  assert.equal(rules.rules.length, 84);
  assert.equal(devices.devices.length, 72);
  assert.equal(new Set(rules.rules.map((r) => r.id)).size, 84);
  assert.equal(new Set(devices.devices.map((d) => d.id)).size, 72);
  assert.equal(new Set(rules.rules.map((r) => r.code)).size, 84);
  assert.equal(new Set(devices.devices.map((d) => d.deviceCode)).size, 72);
});

test('三倍批恰好为原始批的 3 倍（252 / 216）', async () => {
  const rules = await load('scale3', 'rules');
  const devices = await load('scale3', 'devices');
  assert.equal(rules.rules.length, 252);
  assert.equal(devices.devices.length, 216);
  assert.equal(rules.scaleFactor, 3);
  assert.equal(devices.scaleFactor, 3);
  assert.equal(new Set(rules.rules.map((r) => r.id)).size, 252);
  assert.equal(new Set(devices.devices.map((d) => d.id)).size, 216);
});

test('每条规则字段完整且帮助链接指向本工程帮助页锚点', async () => {
  for (const batch of ['original', 'scale3']) {
    const file = await load(batch, 'rules');
    for (const rule of file.rules) {
      for (const field of ['id', 'code', 'itemName', 'categoryKey', 'categoryLabel', 'unit', 'rangeText', 'method', 'cycle', 'helpUrl', 'helpLabel']) {
        assert.ok(typeof rule[field] === 'string' && rule[field].length > 0, `${batch} ${rule.id} 缺字段 ${field}`);
      }
      assert.match(rule.helpUrl, /^\/help\/rules-help\.html#(electrical-primary|electrical-secondary|hvac-power|water-supply|fire-safety|instrumentation)$/);
    }
  }
});

test('每台设备读数/状态合法且详册资源文件存在', async () => {
  const statuses = new Set();
  for (const batch of ['original', 'scale3']) {
    const file = await load(batch, 'devices');
    for (const device of file.devices) {
      assert.ok(['normal', 'watch', 'alarm', 'offline'].includes(device.status), `${device.id} 状态非法`);
      statuses.add(device.status);
      assert.ok(['number', 'string'].includes(typeof device.reading.value));
      assert.match(device.manualUrl, /^\/manuals\/[a-z-]+-detail\.pdf$/);
      const pdfPath = join(ROOT, 'public', device.manualUrl.replace(/^\//, ''));
      assert.ok(existsSync(pdfPath), `详册不存在：${device.manualUrl}`);
      assert.match(device.checkedAt, /^2026-12-10 \d{2}:\d{2}$/);
    }
  }
  assert.deepEqual([...statuses].sort(), ['alarm', 'normal', 'offline', 'watch']);
});

test('帮助附图与帮助页文件齐全', () => {
  for (const path of [
    'public/help/rules-help.html',
    'public/help/devices-help.html',
    'public/help/img/rules-overview.png',
    'public/help/img/field-unit-map.png',
    'public/help/img/status-legend.png',
    'public/favicon.svg',
  ]) {
    assert.ok(existsSync(join(ROOT, path)), `缺少 ${path}`);
  }
});
