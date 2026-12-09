import type { DeviceRecord, DeviceStatus, RuleItem } from './types';

export const STATUS_ORDER: DeviceStatus[] = ['normal', 'watch', 'alarm', 'offline'];

export const STATUS_META: Record<DeviceStatus, { label: string; hint: string }> = {
  normal: { label: '正常', hint: '读数位于标准区间' },
  watch: { label: '关注', hint: '接近阈值，需加强巡检' },
  alarm: { label: '异常', hint: '超出阈值，已触发处置' },
  offline: { label: '离线', hint: '采集链路中断，待现场核实' },
};

export function formatReadingValue(record: DeviceRecord): string {
  const { value, unit } = record.reading;
  if (unit === '') return String(value);
  return `${value} ${unit}`;
}

// 验收脚本通过 esbuild 编译本模块后调用同一函数计算期望单元格文本，
// 保证页面呈现与配置数据的逐字段比对不存在格式口径漂移。
export function expectedRuleCell(rule: RuleItem, field: string): string {
  switch (field) {
    case 'code':
      return rule.code;
    case 'itemName':
      return rule.itemName;
    case 'unit':
      return rule.unit;
    case 'rangeText':
      return rule.rangeText;
    case 'methodCycle':
      return `${rule.method} · ${rule.cycle}`;
    case 'helpLabel':
      return rule.helpLabel;
    default:
      return '';
  }
}

export function expectedDeviceCell(device: DeviceRecord, field: string): string {
  switch (field) {
    case 'deviceCode':
      return device.deviceCode;
    case 'deviceName':
      return device.deviceName;
    case 'reading':
      return formatReadingValue(device);
    case 'status':
      return STATUS_META[device.status].label;
    case 'locationModel':
      return `${device.location} · ${device.model}`;
    case 'checkedAt':
      return device.checkedAt;
    case 'manualLabel':
      return device.manualLabel;
    default:
      return '';
  }
}

export function normalizeText(value: string): string {
  return value.replace(/\s+/g, '').trim();
}
