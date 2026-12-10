import { mkdirSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..');
const SEED = 20261211;
const HEADERS = ['记录序号', '样品名称', '材料牌号', '试验条件', '试验标准', '备注'];
const STANDARD = 'GB/T 228.1-2021';

function mulberry32(seed) {
  let state = seed >>> 0;
  return function next() {
    state = (state + 0x6d2b79f5) >>> 0;
    let t = state;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function csvEscape(value) {
  const text = String(value);
  const needsQuote =
    text.includes(',') ||
    text.includes('"') ||
    text.includes('\n') ||
    text.includes('\r') ||
    text.includes('\t') ||
    text !== text.trim();
  if (!needsQuote) return text;
  return `"${text.replace(/"/g, '""')}"`;
}

function toCsv(rows) {
  const lines = [HEADERS.map(csvEscape).join(',')];
  for (const row of rows) lines.push(HEADERS.map((header) => csvEscape(row[header] ?? '')).join(','));
  return `${lines.join('\n')}\n`;
}

// 每条精编用例：bad 为设计中的期望判定 [类别, 命中表头]；null 表示合法记录。
const CURATED = [
  ['C01', '碳素钢金相试样 A-01', '45', '室温 23 ℃，轴向拉伸', '金相备注：组织含 Fe₃C 与 α-Fe；常见结构式 H₂O、H₂SO₄、Al₂O₃、Ca(OH)₂、Fe₃O₄ 已核对。', null],
  ['C02', '低合金高强钢圆棒', 'Q355B', '拉伸速率 2 mm/min，标距 50 mm', '力学指标：规定塑性延伸强度 Rₚ₀.₂ = 355 MPa；抗拉强度 Rₘ = 490 MPa；断后伸长率 A = 22%；断面收缩率 Z = 45%；弹性模量 E = 2.06×10⁵ MPa。', null],
  ['C03', '不锈钢棒材 Φ10', '304', '23 ± 2 ℃，相对湿度 50%；载荷 120 kN', '试样直径 Φ10 mm，标距 L₀ = 50 mm；应力 250 N/mm²（即 250 MPa）；引伸计精度 ±0.5%。', null],
  ['C04', '有机涂层基底试片', 'PET-Coat', '室温干燥环境，拉伸速度 5 mm/min', '结构式核对：CH₃–CH₂–OH 体系；官能团 –OH、–NH₂、–COOH；聚合物链 [–CH₂–CH₂–]ₙ，双键 CH₂=CH₂，三键 HC≡CH。', null],
  ['C05', '低温韧性钢板', 'Q345D', '温度区间 −20 ℃～+80 ℃，速率 0.0025 s⁻¹', '判据：σ_b ≥ 400 MPa 且 δ₅ ≥ 14%；试验速率 0.0025 s⁻¹；设备误差 ±0.5%；低温槽温度 −20 ℃。', null],
  ['C06', '多层焊道拉伸板', 'Q235B', '室温，横截面积 S₀ = 78.5 mm²', '多行说明：\n第一行：原始记录核对无误\n第二行：断口位于标距内\n  第三行带前导空格与制表\t分隔\n末行：数据并入当日台账。', null],
  ['C07', '带首尾空白的样件', '20', '常规室温拉伸', '   备注字段首尾各保留三个空格   ', null],
  ['C08', '45号优质碳素结构钢圆棒（Φ20×600 mm）', '45', '室温 20 ℃，标距 L₀ = 100 mm', '多字节样品名含规格符号；车削试样，表面粗糙度 Ra 3.2；同一批次三件平行。', null],
  ['C09', '钛合金锻件试样 A-07', 'TC4', '350 ℃ 高温拉伸，保温 20 min', '钛合金 α+β 两相组织；高温抗拉强度 Rₘ 约 895 MPa；样品名与条件均为多字节中文描述。', null],
  ['C10', '化学浸泡后拉伸样', '304L', '浸泡液 H2SO4 质量分数 5%', 'ASCII 结构式备用写法核对：H2SO4 溶液、Fe3C 渗碳体、Ca(OH)2、[Si-O]n 链、CH3-CH2-OH 溶剂。', null],
  ['C11', '旧记录转录样件', 'Q235', '室温拉伸', '旧系统以实体书写下标：&lt;sub&gt;2&lt;/sub&gt; 为下标旧记法；本批统一按 Unicode 下标 H₂O、CO₂ 录入。', null],
  ['C12', '拉伸-2026-1211-甲', 'Q355B', '环境 20 ℃，夹具对中偏差 ≤ 0.2 mm', '全角标点与单位混合：试样编号 拉伸-2026-1211-甲；对中偏差 ≤ 0.2 mm；结果符合 GB/T 228.1-2021。', null],
  ['C13', '带制表符条件的试样', '40Cr', '室温\t速率 2 mm/min\t标距 50 mm', '试验条件字段内含制表分隔；备注无异常，断口呈杯锥状。', null],
  ['C14', '含引号说明的记录', 'Q235B', '室温拉伸', '设备提示“载荷校准完成”，备注原文使用双引号：仪器输出 "CAL OK"，已与校准证书核对。', null],
  ['C15', '长多行备注样件', '304', '室温，速率 1 mm/min', '收样核对说明：\n\n第一阶段：清点试样数量与编号。\n第二阶段：核对夹具与引伸计。\n\n结论：六件全部可进入预览核对。', null],
  ['C16', '面积单位换算样', '6061-T6', '标距 25 mm，截面积 19.6 mm²', '单位组合：截面积 mm²、体积 cm³、加速度 m/s²；应力换算 1 MPa = 1 N/mm²。', null],
  ['C17', '宽温域试验样', 'Q690D', '−40 ℃ 至 200 ℃ 多温点', '温域符号：−40 ℃、+200 ℃；温度偏差 ±2 ℃；数据点间隔 5 ℃。', null],
  ['C18', '06Cr19Ni10 冷轧板', '06Cr19Ni10', '板材厚度 δ = 2.0 mm，室温', '样品名含牌号与厚度：304 不锈钢冷轧板 06Cr19Ni10（δ=2.0 mm）；备注记录轧制方向与取样方向。', null],
  ['C19', '标准对标试样', 'Q235B', '按 GB/T 228.1-2021 执行', '横截面积 S₀ = 78.5 mm²；原始标距 L₀ = 50 mm（比例标距 5.65√S₀）；断后标距 L_u = 62 mm。', null],
  ['C20', 'CRLF 多行备注样', '45', '室温拉伸', '首行使用 CRLF 分行\r\n第二行保留 Windows 换行\r\n第三行：换行属于字段内容。', null],
  ['C21', '首行空行备注', 'Q345R', '室温', '\n首行为空行\n第二行是有效说明\n第三行结束。', null],
  ['C22', '尾行换行备注', 'Q235', '室温', '备注最后保留换行：本行之后有一个换行\n', null],
  ['C23', 'PET 聚酯拉伸样', 'PET', '23 ℃，拉伸速率 10 mm/min', '聚合物重复单元：[–O–CH₂–CH₂–O–CO–C₆H₄–CO–]ₙ；苯环以 C₆H₄ 表示；结晶度约 35%。', null],
  ['C24', '引伸计标距样', '42CrMo', '引伸计标距 Lₑ = 50 mm', '下标 e 写作 Lₑ；屈服阶段平台明显；RₑH = 640 MPa，Rₘ = 780 MPa。', null],
  ['C25', '表面质量样件', 'Q235B', '室温，表面 Ra 3.2', '粗糙度 Ra 3.2；厚度公差 ±0.1 mm；备注含百分号与公差：伸长率 26 ± 2%。', null],
  ['C26', 'H 型钢拉伸取样', 'Q355B', '翼缘与腹板分别取样', '样品名：Q355B 低合金高强度结构钢热轧 H 型钢 H200×200×8×12；规格符号 × 与数字连写。', null],
  ['C27', '加载路径描述样', 'Q235', '位移控制，速率 2 mm/min', '加载路径：弹性段 → 屈服平台 → 强化段 → 颈缩；ΔL = L_u − L₀ ≈ 24 mm；∑ 数据点 1200 个。', null],
  ['C28', '引号加多行复合备注', '304', '室温', '多行说明含引号：\n第一行：试验员备注 "平行样三件"\n第二行：断口位置一致\n第三行：可并入台账。', null],
  ['C29', '纯空白备注记录', 'Q235B', '室温', '\t\t', null],
  ['C30', '中英混排条件记录', 'TC4', 'Test at 23 ℃, strain rate 0.0025 s⁻¹', '中英混排：tensile coupon TC4，gauge length 50 mm；合法上下标与单位齐全，等待预览核对。', null],
  ['B01', '脚本标签注入记录', 'Q235B', '室温拉伸', '<script>alert("xss")</script>', [['markup-structure', '备注']]],
  ['B02', '图片事件注入记录', 'Q355B', '室温', '样品外观见图：<img src="x" onerror="alert(document.cookie)">', [['markup-structure', '备注'], ['event-handler', '备注']]],
  ['B03', 'SVG 事件注入记录', '304', '室温', '<svg/onload=alert(1)>', [['markup-structure', '备注'], ['event-handler', '备注']]],
  ['B04', '脚本协议链接记录', 'Q235', '室温', '复核入口 javascript:alert(document.cookie)', [['script-protocol', '备注']]],
  ['B05', '数据协议附件记录', 'Q345B', '室温', '附件 data:text/html,<script>alert(1)</script>', [['script-protocol', '备注'], ['markup-structure', '备注']]],
  ['B06', 'HTML 注释残留记录', 'Q235B', '室温', '<!-- 待复核标记：旧导入残留，需确认来源 -->', [['markup-structure', '备注']]],
  ['B07', '内嵌框架记录', '304L', '室温', '<iframe src="http://127.0.0.1:9/leak"></iframe>', [['markup-structure', '备注']]],
  ['B08', '模板插值未替换', 'Q235B', '室温', '台账字段已被模板替换 {{ledger.append(row)}}，请重录备注。', [['template-marker', '备注']]],
  ['B09', '环境变量模板记录', 'Q355B', '室温', '导出路径 ${process.env.HOME}/ledger.csv 未展开。', [['template-marker', '备注']]],
  ['B10', '服务端模板标记记录', 'Q235', '室温', '<%= request.getParameter("note") %>', [['template-marker', '备注']]],
  ['B11', '响铃控制字符记录', '45', '室温', '仪器响铃异常\u0007请人工复核该字段。', [['control-character', '备注']]],
  ['B12', '空字符损坏记录', '40Cr', '室温', '字段含空字符\u0000，导出文件疑似损坏。', [['control-character', '备注']]],
  ['B13', '样品名控制字符', '45', '室温', '正常备注：样品名中混入控制字符。', [['control-character', '样品名称']]],
  ['B14', '条件字段事件属性', 'Q235B', 'onclick=submitLedger()', '试验条件被写成事件属性片段。', [['event-handler', '试验条件']]],
  ['B15', '批次召回占位标记', 'Q355B', '室温', '批次召回标记 [[RECALL-20261211-07]]，需隔离对应备注。', [['template-marker', '备注']]],
  ['B16', '折叠面板事件记录', '304', '室温', '<details open ontoggle=alert(1)>', [['markup-structure', '备注'], ['event-handler', '备注']]],
  ['B17', 'VBScript 协议记录', 'Q235', '室温', '旧版协议 vbscript:MsgBox(1)', [['script-protocol', '备注']]],
  ['B18', '合法公式夹带注入', 'TC4', '室温 23 ℃', 'H₂SO₄ 配比 1:1；异常片段 <img src=x onerror=alert(2)>，公式部分合法但整字段需重录。', [['markup-structure', '备注'], ['event-handler', '备注']]],
  ['B19', '样品名夹带标签', 'Q235', '室温', '备注正常：样品名字段含标签。', [['markup-structure', '样品名称']]],
  ['B20', '条件字段纵向制表符', '40Cr', '室温\u000b速率异常', '条件中混入 U+000B 控制字符。', [['control-character', '试验条件']]],
];

// B13/B19 的危险内容位于样品名字段，需要在生成行时把标记放入对应列。
function buildCuratedRow(entry, index) {
  const [id, sampleName, grade, condition, note, bad] = entry;
  let name = sampleName;
  let cond = condition;
  let remark = note;
  if (id === 'B13') name = '45钢\u0001拉伸试样';
  if (id === 'B19') name = '拉伸试样<img src="x">';
  if (id === 'B20') cond = '室温\u000b速率异常';
  return {
    id,
    row: {
      记录序号: `TR-20261211-${String(index + 1).padStart(3, '0')}`,
      样品名称: name,
      材料牌号: grade,
      试验条件: cond,
      试验标准: STANDARD,
      备注: remark,
    },
    bad: bad ?? [],
  };
}

const SAMPLE_POOL = [
  ['45号钢棒', '45'], ['Q235B 钢板', 'Q235B'], ['Q355B 型钢', 'Q355B'],
  ['304 不锈钢板', '304'], ['316L 不锈钢管', '316L'], ['TC4 钛合金棒', 'TC4'],
  ['6061 铝棒', '6061-T6'], ['40Cr 调质钢', '40Cr'], ['06Cr19Ni10 冷轧板', '06Cr19Ni10'],
  ['Q345D 低温板', 'Q345D'], ['Q690D 高强板', 'Q690D'], ['20 号无缝管', '20'],
];

const CLEAN_NOTE_BUILDERS = [
  (r, i) => `平行样 ${i % 3 + 1} 件；结构式 H₂O、Fe₃C、Al₂O₃ 核对无误；Rₘ=${(420 + Math.floor(r() * 120))} MPa。`,
  (r, i) => `多行说明：\n第 ${i + 1} 条记录断口位于标距内\n温度 23 ± 2 ℃，速率 2 mm/min\n单位 N/mm² 与 MPa 已换算。`,
  (r, i) => `样品 ${i + 1} 含下标 Rₚ₀.₂ 与上标 10⁵；弹性模量 E=2.06×10⁵ MPa；伸长率 δ₅=${(18 + Math.floor(r() * 12))}%。`,
  (r, i) => `结构式记录：CH₃–CH₂–OH、–COOH、[–CH₂–CH₂–]ₙ；双键 CH₂=CH₂；Φ${8 + (i % 12)} mm 试样。`,
  (r, i) => `首尾空白用例：  编号 ${i + 1} 前后保留空格  \t 制表分隔。`,
  (r, i) => `判据 σ_b ≥ ${(380 + Math.floor(r() * 80))} MPa；ΔL ≈ ${(20 + r() * 8).toFixed(1)} mm；路径 弹性段→屈服→颈缩。`,
  (r, i) => `ASCII 写法 H2SO4/Fe3C/Ca(OH)2/[Si-O]n；标准 GB/T 228.1-2021；记录序号 ${i + 1}。`,
  (r, i) => `旧记法 &lt;sub&gt; 已按 Unicode 下标转换：CO₂、H₂SO₄、Ca(OH)₂；文本逐字保留。`,
  (r, i) => `低温 ${-20 - (i % 20)} ℃ 与高温 ${100 + (i % 100)} ℃ 区间；偏差 ±1 ℃；湿度 ${45 + (i % 20)}%。`,
  (r, i) => `复合备注含引号：仪器输出 "CAL ${100 + i}"；换行第二行；\t制表与多字节中文混合。`,
  (r, i) => `聚合物 [–O–CH₂–CH₂–O–CO–C₆H₄–CO–]ₙ；厚度 δ=${(1 + r() * 3).toFixed(1)} mm；Ra 3.2。`,
  (r, i) => `空白行测试：\n\n首行后有空行\n末行数据；记录 ${i + 1} 可预览。`,
];

const BULK_BAD_PATTERNS = [
  { note: '<script>alert(1)</script>', bad: [['markup-structure', '备注']] },
  { note: '<img src=x onerror=alert(1)>', bad: [['markup-structure', '备注'], ['event-handler', '备注']] },
  { note: '<svg/onload=alert(1)>', bad: [['markup-structure', '备注'], ['event-handler', '备注']] },
  { note: 'javascript:alert(1)', bad: [['script-protocol', '备注']] },
  { note: '<!-- bulk marker -->', bad: [['markup-structure', '备注']] },
  { note: '{{bulk.template(row)}}', bad: [['template-marker', '备注']] },
  { note: '${BULK_SECRET}', bad: [['template-marker', '备注']] },
  { note: '异常控制\u0007字符', bad: [['control-character', '备注']] },
  { note: '<iframe src="http://127.0.0.1:9/x"></iframe>', bad: [['markup-structure', '备注']] },
  { note: '<details ontoggle=alert(1)>', bad: [['markup-structure', '备注'], ['event-handler', '备注']] },
];

function buildBulkRecords(count) {
  const rng = mulberry32(SEED ^ 0x9e3779b9);
  const rows = [];
  const oracle = [];
  let badCursor = 0;
  for (let k = 0; k < count; k += 1) {
    const globalIndex = 50 + k + 1;
    const recordNo = `TR-20261211-${String(globalIndex).padStart(3, '0')}`;
    if (k % 15 === 14) {
      const pattern = BULK_BAD_PATTERNS[badCursor % BULK_BAD_PATTERNS.length];
      badCursor += 1;
      const row = {
        记录序号: recordNo,
        样品名称: `${SAMPLE_POOL[k % SAMPLE_POOL.length][0]}（批量异常 ${badCursor}）`,
        材料牌号: SAMPLE_POOL[k % SAMPLE_POOL.length][1],
        试验条件: '室温 23 ℃，速率 2 mm/min',
        试验标准: STANDARD,
        备注: `批量第 ${globalIndex} 条：${pattern.note}`,
      };
      rows.push(row);
      oracle.push({
        index: globalIndex, recordNo, caseId: `BULK-BAD-${String(badCursor).padStart(2, '0')}`,
        cells: row,
        verdict: 'quarantine',
        expectedReasons: pattern.bad.map(([category, field]) => ({ category, field })),
      });
    } else {
      const pool = SAMPLE_POOL[Math.floor(rng() * SAMPLE_POOL.length)];
      const builder = CLEAN_NOTE_BUILDERS[Math.floor(rng() * CLEAN_NOTE_BUILDERS.length)];
      const row = {
        记录序号: recordNo,
        样品名称: `${pool[0]}${k % 7 === 0 ? `·批次${String(globalIndex).slice(-3)}` : ''}`,
        材料牌号: pool[1],
        试验条件: `室温 ${20 + Math.floor(rng() * 6)} ℃；拉伸速率 ${(0.5 + rng() * 4).toFixed(1)} mm/min；标距 ${[50, 100, 25][Math.floor(rng() * 3)]} mm`,
        试验标准: STANDARD,
        备注: builder(rng, k),
      };
      rows.push(row);
      oracle.push({
        index: globalIndex, recordNo, caseId: `BULK-OK-${String(k + 1).padStart(3, '0')}`,
        cells: row, verdict: 'pass', expectedReasons: [],
      });
    }
  }
  return { rows, oracle };
}

const curatedBuilt = CURATED.map(buildCuratedRow);
const curatedRows = curatedBuilt.map((item) => item.row);
const curatedOracle = curatedBuilt.map((item, i) => ({
  index: i + 1,
  recordNo: item.row.记录序号,
  caseId: item.id,
  cells: item.row,
  verdict: item.bad.length > 0 ? 'quarantine' : 'pass',
  expectedReasons: item.bad.map(([category, field]) => ({ category, field })),
}));

const bulk = buildBulkRecords(450);
const allRows = [...curatedRows, ...bulk.rows];
const allOracle = [...curatedOracle, ...bulk.oracle];

function summarize(oracleRecords) {
  const categoryCounts = {};
  for (const record of oracleRecords) {
    for (const reason of record.expectedReasons) {
      categoryCounts[reason.category] = (categoryCounts[reason.category] ?? 0) + 1;
    }
  }
  return {
    total: oracleRecords.length,
    pass: oracleRecords.filter((r) => r.verdict === 'pass').length,
    quarantine: oracleRecords.filter((r) => r.verdict === 'quarantine').length,
    reasonCount: oracleRecords.reduce((sum, r) => sum + r.expectedReasons.length, 0),
    categoryCounts,
  };
}

const outData = join(ROOT, 'public', 'data');
const outOracle = join(ROOT, 'data', 'oracle');
mkdirSync(outData, { recursive: true });
mkdirSync(outOracle, { recursive: true });

writeFileSync(join(outData, 'tensile_records_50.csv'), toCsv(curatedRows), 'utf8');
writeFileSync(join(outData, 'tensile_records_500.csv'), toCsv(allRows), 'utf8');
writeFileSync(
  join(outOracle, 'tensile_records_50.expected.json'),
  JSON.stringify({ format: 'tensile-oracle-v1', seed: SEED, scale: 50, headers: HEADERS, records: curatedOracle }, null, 2) + '\n',
  'utf8',
);
writeFileSync(
  join(outOracle, 'tensile_records_500.expected.json'),
  JSON.stringify({ format: 'tensile-oracle-v1', seed: SEED, scale: 500, headers: HEADERS, records: allOracle }, null, 2) + '\n',
  'utf8',
);

const caseIndex = {};
for (const record of curatedOracle) caseIndex[record.caseId] = record.index;
const manifest = {
  format: 'tensile-dataset-manifest-v1',
  seed: SEED,
  generatedBy: 'scripts/generate-data.mjs',
  spec: 'docs/field-format.md',
  headers: HEADERS,
  datasets: {
    '50': { csv: 'public/data/tensile_records_50.csv', oracle: 'data/oracle/tensile_records_50.expected.json', ...summarize(curatedOracle) },
    '500': { csv: 'public/data/tensile_records_500.csv', oracle: 'data/oracle/tensile_records_500.expected.json', prefixOf50: '前 50 条与 50 条档逐行相同', ...summarize(allOracle) },
  },
  curatedCaseIndex: caseIndex,
  auditCap: 48,
};
writeFileSync(join(ROOT, 'data', 'manifest.json'), JSON.stringify(manifest, null, 2) + '\n', 'utf8');

console.log('[generate-data] 50 档', JSON.stringify(manifest.datasets['50']));
console.log('[generate-data] 500 档', JSON.stringify(manifest.datasets['500']));
