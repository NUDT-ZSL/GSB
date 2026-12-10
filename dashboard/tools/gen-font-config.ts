/**
 * 汇总两种规模数据与界面文案实际使用到的全部字符，
 * 输出字体子集配置，避免字体分片携带无关字形而浪费首屏字节。
 */
import { readFileSync, writeFileSync, readdirSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const root = resolve(here, '..');

const UI_TEXT = [
  '楼栋电梯运行状态看板', '楼层图层', '维保状态', '故障记录',
  '楼层代号', '电梯台数', '最近故障代码', '升级时间', '运行读数',
  '无维保记录', '运行中', '已停用', '维保中', '楼栋名称',
  '机房笔记本视口', '大屏视口', '弱网', '常速', '加载中', '骨架屏',
  '视口平移', '相邻楼栋', '单部电梯楼栋', '超多电梯楼栋', '全部楼层',
  '台', '部', '层', '号', '楼', '栋', '苑', '地下', '顶层', '阁楼', '机房层', '避难层',
  '电梯分布', '在线', '离线', '确认', '读数归属', '切换',
  'Elevator Operations Dashboard', 'Floor', 'Elevators', 'Fault', 'Updated',
  'No maintenance record', 'Running', 'Stopped', 'Maintenance', 'Building',
];

function collect(): { cjk: string; latin: string } {
  const chars = new Set<string>();
  for (const text of UI_TEXT) for (const ch of text) chars.add(ch);

  for (const scale of ['base', 'scale3x']) {
    const dir = resolve(root, 'generated/data', scale);
    for (const name of readdirSync(dir)) {
      if (!name.endsWith('.json')) continue;
      const raw = readFileSync(resolve(dir, name), 'utf8');
      for (const ch of raw) {
        if (/[^\s"\\/:,{}\[\]0-9.\-]/.test(ch)) chars.add(ch);
      }
    }
  }

  const cjk: string[] = [];
  const latin: string[] = [];
  for (const ch of chars) {
    const code = ch.codePointAt(0)!;
    if (code >= 0x2e80) cjk.push(ch);
    else latin.push(ch);
  }
  return { cjk: cjk.sort().join(''), latin: latin.sort().join('') };
}

const { cjk, latin } = collect();
const config = {
  sources: {
    regular: '/mnt/c/Windows/Fonts/msyh.ttc',
    bold: '/mnt/c/Windows/Fonts/msyhbd.ttc',
  },
  // 英文分片仅需拉丁/数字/标点；中文分片含 CJK 及界面所需符号。
  subsets: {
    'zh-regular': { source: 'regular', text: `${cjk}${latin}` },
    'zh-bold': { source: 'bold', text: `${cjk}${latin}` },
    'en-regular': { source: 'regular', text: latin },
    'en-bold': { source: 'bold', text: latin },
  },
  counts: { cjk: [...cjk].length, latin: [...latin].length },
};

writeFileSync(resolve(root, 'generated/fonts/font-config.json'), JSON.stringify(config));
console.log(`[font-config] cjk=${config.counts.cjk} latin=${config.counts.latin}`);
