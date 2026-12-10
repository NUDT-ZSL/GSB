import type { CategoryCode } from './types';

export const FIELD_FORMAT_VERSION = 'field-format-v1.0';

export const AUDIT_CAP = 48;

export interface FieldSpec {
  key: string;
  label: string;
  headers: string[];
  required: boolean;
}

// 与 docs/field-format.md 同源的字段定义；表头匹配按别名收敛到规范字段。
export const FIELD_SPECS: FieldSpec[] = [
  {
    key: 'recordNo',
    label: '记录序号',
    headers: ['记录序号', '序号', 'record_no', 'recordId', 'record_id', '编号'],
    required: true,
  },
  {
    key: 'sampleName',
    label: '样品名称',
    headers: ['样品名称', '样品名', '试样名称', 'sample_name', 'sampleName'],
    required: true,
  },
  {
    key: 'materialGrade',
    label: '材料牌号',
    headers: ['材料牌号', '牌号', 'material_grade', 'materialGrade', 'grade'],
    required: false,
  },
  {
    key: 'testCondition',
    label: '试验条件',
    headers: ['试验条件', '条件', 'test_condition', 'testCondition', 'condition'],
    required: true,
  },
  {
    key: 'testStandard',
    label: '试验标准',
    headers: ['试验标准', '标准号', '标准', 'test_standard', 'standard'],
    required: false,
  },
  {
    key: 'remark',
    label: '备注',
    headers: ['备注', '备注说明', '说明', 'remark', 'remarks', 'notes', 'note'],
    required: false,
  },
];

export const CATEGORY_META: Record<CategoryCode, { label: string; description: string }> = {
  'control-character': {
    label: '非法控制字符',
    description: '字段含制表、换行、回车之外的 C0/C1 控制字符，来源不可信，需该字段重录。',
  },
  'markup-structure': {
    label: '标记结构',
    description: '字段含标签、注释、CDATA 或文档声明等可形成原生元素的标记字符串。',
  },
  'event-handler': {
    label: '事件属性',
    description: '字段含 on* 事件属性写法，若按 HTML 解析会形成事件绑定。',
  },
  'script-protocol': {
    label: '脚本协议',
    description: '字段含 javascript:、vbscript: 或 text/html 的 data: 等脚本协议片段。',
  },
  'template-marker': {
    label: '模板标记',
    description: '字段含 {{ }}、${ }、<% %>、[[ ]] 等模板/占位标记，不属于规范描述书写形式。',
  },
};

export function resolveFieldKey(header: string): string {
  const normalized = header.trim().toLowerCase();
  for (const spec of FIELD_SPECS) {
    if (spec.headers.some((alias) => alias.toLowerCase() === normalized)) return spec.key;
  }
  return `custom:${header}`;
}

export function fieldLabel(header: string): string {
  const key = resolveFieldKey(header);
  const spec = FIELD_SPECS.find((item) => item.key === key);
  return spec?.label ?? header;
}
