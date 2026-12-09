#!/usr/bin/env node
// 将唯一配置数据源 data/inspection 原样拷贝到构建产物 dist/data，
// 使本地静态服务与页面运行时读取的配置、验收比对的配置文件完全同源。
import { cp, mkdir } from 'node:fs/promises';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..');
const SRC = join(ROOT, 'data', 'inspection');
const DEST = join(ROOT, 'dist', 'data');

await mkdir(DEST, { recursive: true });
await cp(SRC, DEST, { recursive: true });
console.log(`[copy-data] ${SRC} -> ${DEST}`);
