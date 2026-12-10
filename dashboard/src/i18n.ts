import type { Lang } from './types.js';

const ZH = {
  title: '楼栋电梯运行状态看板',
  layer: '楼层图层',
  floorCode: '楼层代号',
  elevators: '电梯台数',
  fault: '最近故障代码',
  upgradedAt: '升级时间',
  noRecord: '无维保记录',
  running: '运行中',
  stopped: '已停用',
  maintenance: '维保中',
  building: '楼栋名称',
  reading: '运行读数',
  skeleton: '加载中…',
  panHint: '视口平移查看相邻楼栋',
  langSwitch: 'EN',
  floors: '层',
  units: '台',
};

const EN: Record<keyof typeof ZH, string> = {
  title: 'Elevator Operations Dashboard',
  layer: 'Floor Layer',
  floorCode: 'Floor',
  elevators: 'Elevators',
  fault: 'Latest Fault',
  upgradedAt: 'Updated',
  noRecord: 'No maintenance record',
  running: 'Running',
  stopped: 'Stopped',
  maintenance: 'Maintenance',
  building: 'Building',
  reading: 'Readings',
  skeleton: 'Loading…',
  panHint: 'Pan to adjacent buildings',
  langSwitch: '中文',
  floors: 'F',
  units: '',
};

export function t(lang: Lang): Record<keyof typeof ZH, string> {
  return lang === 'zh' ? ZH : EN;
}

export function formatTime(iso: string, lang: Lang): string {
  const d = new Date(iso);
  const pad = (n: number) => String(n).padStart(2, '0');
  const ymd = `${d.getUTCFullYear()}-${pad(d.getUTCMonth() + 1)}-${pad(d.getUTCDate())}`;
  const hm = `${pad(d.getUTCHours())}:${pad(d.getUTCMinutes())}`;
  return lang === 'zh' ? `${ymd} ${hm}` : `${ymd} ${hm} UTC`;
}
