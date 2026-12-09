// 本班次本地资料的场景定义：剪贴板粘贴包 + 逐表示采信口径（期望值）。
// 引擎只读取 batch.json 做裁定；本文件与 build-data.mjs 共同生成随库交付的
// data/batch/batch.json 与 data/criteria/acceptance-criteria.json（验收口径清单）。

export const SITE_ORIGIN = 'https://repair.example.gov.cn';
export const PLATFORM_PRIORITY = ['text/html', 'text/plain', 'image/png', 'image/jpeg', 'image/gif', 'image/webp'];
export const BATCH_ID = 'BATCH-20261210-AM';
export const SHIFT = '2026-12-10 早班（08:00-16:00）';
export const OPERATOR = '值班员·林岚';

const DECLARED_COLLAB = {
  declared: true,
  systemId: 'collab-dispatch-v2',
  label: '已声明协作系统·社区报修协作平台 v2',
  channel: 'collaboration-system',
};
const DECLARED_CALL = {
  declared: true,
  systemId: 'call-bridge-3',
  label: '已声明协作系统·来电登记桥接',
  channel: 'phone-bridge',
};

export function deepWrap(depth, inner) {
  return `<span class="nested" data-depth="${depth}">${'<span>'.repeat(depth)}${inner}${'</span>'.repeat(depth)}</span>`;
}

// 与 src/core/encoding.ts + links.ts 相同的归一化口径，用于生成清单中的期望去向。
export function canonicalizeUrl(raw, base = `${SITE_ORIGIN}/`) {
  let current = raw;
  for (let round = 0; round < 12; round += 1) {
    let next = current
      .replace(/&#x([0-9a-fA-F]+);?/g, (m, h) => String.fromCodePoint(parseInt(h, 16)))
      .replace(/&#(\d+);?/g, (m, d) => String.fromCodePoint(parseInt(d, 10)))
      .replace(/&amp;/g, '&').replace(/&lt;/g, '<').replace(/&gt;/g, '>')
      .replace(/&quot;/g, '"').replace(/&#39;/g, "'").replace(/&nbsp;/g, ' ');
    try {
      const decoded = decodeURIComponent(next);
      if (decoded !== next) next = decoded;
    } catch { /* malformed escape */ }
    if (next === current) break;
    current = next;
  }
  const normalized = current.trim();
  try {
    return new URL(normalized, /^[a-z][a-z0-9+.-]*:\/\//i.test(normalized) ? normalized : base).href;
  } catch {
    return normalized;
  }
}

const png = (path, draw, width = 480, height = 300) => ({ path: `assets/${path}`, kind: 'png', draw, width, height });

export function buildScenarios() {
  return [
    {
      id: 'PKG-001', workOrderId: 'WO-20261210-001', receivedAt: '2026-12-10T08:02:11+08:00',
      title: '只带纯文本·来电桥接', tags: ['plain-only', 'declared', 'boundary-text'],
      source: DECLARED_CALL,
      reps: [
        { id: 'r-text', mimeType: 'text/plain', kind: 'text', content: [
          '【来电登记】外部来电者口述，桥接系统一次性粘贴',
          '故障描述：1号楼1层大堂自来水管接口渗漏，地面积水',
          '部位编号：A-1F-008',
          '预约时段：2026-12-10 09:00-11:00',
          '来电人：周女士 138****2041',
        ].join('\n') },
      ],
      assets: [],
      linkExpectations: [], imageExpectations: [],
      expect: {
        legal: true, verdict: 'accept', selectedRep: 'r-text', selectedMime: 'text/plain', sourceDeclared: true,
        fields: { description: '1号楼1层大堂自来水管接口渗漏，地面积水', locationCode: 'A-1F-008', appointmentSlot: '2026-12-10 09:00-11:00' },
      },
    },
    {
      id: 'PKG-002', workOrderId: 'WO-20261210-002', receivedAt: '2026-12-10T08:11:42+08:00',
      title: '纯文本含站内依据链接', tags: ['plain-only', 'linkify', 'declared'],
      source: DECLARED_COLLAB,
      reps: [
        { id: 'r-text', mimeType: 'text/plain', kind: 'text', content: [
          '故障描述：2号楼电梯运行异响且偶发停层',
          '部位编号：C-2F-014',
          '预约时段：2026-12-10 13:00-15:00',
          '依据链接：https://repair.example.gov.cn/evidence/EV-20261210-002',
        ].join('\n') },
      ],
      assets: [],
      linkExpectations: [{ raw: 'https://repair.example.gov.cn/evidence/EV-20261210-002', kind: 'internal', tag: 'text-url' }],
      imageExpectations: [],
      expect: {
        legal: true, verdict: 'accept', selectedRep: 'r-text', selectedMime: 'text/plain', sourceDeclared: true,
        fields: { description: '2号楼电梯运行异响且偶发停层', locationCode: 'C-2F-014', appointmentSlot: '2026-12-10 13:00-15:00' },
      },
    },
    {
      id: 'PKG-003', workOrderId: 'WO-20261210-003', receivedAt: '2026-12-10T08:19:05+08:00',
      title: '只带位图截图·协作系统现场照片', tags: ['image-only', 'bitmap', 'declared', 'boundary-image'],
      source: DECLARED_COLLAB,
      reps: [
        { id: 'r-image', mimeType: 'image/png', kind: 'bitmap', fileName: 'p03-corridor-light.png', localPath: 'assets/bitmaps/p03-corridor-light.png', mediaType: 'image/png', width: 480, height: 300, sizeBytes: 0 },
      ],
      assets: [png('bitmaps/p03-corridor-light.png', 'corridor-light')],
      linkExpectations: [], imageExpectations: [],
      expect: { legal: true, verdict: 'accept', selectedRep: 'r-image', selectedMime: 'image/png', sourceDeclared: true },
    },
    {
      id: 'PKG-004', workOrderId: 'WO-20261210-004', receivedAt: '2026-12-10T08:26:33+08:00',
      title: '单字符表示混入·富文本完整为准', tags: ['single-char', 'priority-html', 'declared', 'boundary-char'],
      source: DECLARED_COLLAB,
      reps: [
        { id: 'r-plain-char', mimeType: 'text/plain', kind: 'text', content: '修', note: '值班员误触的单字符粘贴片段' },
        { id: 'r-html', mimeType: 'text/html', kind: 'html', baseUri: `${SITE_ORIGIN}/`, content: [
          '<p><strong>协作系统故障单（正式表示）</strong></p>',
          '<p>故障描述：2号楼2层楼梯间扶手松动摇晃</p>',
          '<p>部位编号：B-2F-009</p>',
          '<p>预约时段：2026-12-10 11:00-13:00</p>',
          '<p>依据：<a href="/evidence/EV-20261210-004">EV-20261210-004</a></p>',
        ].join('') },
      ],
      assets: [],
      linkExpectations: [{ raw: '/evidence/EV-20261210-004', kind: 'internal', tag: 'a' }],
      imageExpectations: [],
      expect: {
        legal: true, verdict: 'accept', selectedRep: 'r-html', selectedMime: 'text/html', sourceDeclared: true,
        fields: { description: '2号楼2层楼梯间扶手松动摇晃', locationCode: 'B-2F-009', appointmentSlot: '2026-12-10 11:00-13:00' },
      },
    },
    {
      id: 'PKG-005', workOrderId: 'WO-20261210-005', receivedAt: '2026-12-10T08:34:57+08:00',
      title: '编号时段互相矛盾·纯文本旧值 vs 富文本新值', tags: ['contradiction', 'stale-plain', 'priority-html', 'headline'],
      source: DECLARED_COLLAB,
      reps: [
        { id: 'r-plain-old', mimeType: 'text/plain', kind: 'text', content: [
          '故障描述：3号楼3层走廊照明灯不亮',
          '部位编号：B-3F-017',
          '预约时段：2026-12-09 14:00-16:00',
        ].join('\n'), note: '来电者口述的旧登记片段' },
        { id: 'r-html', mimeType: 'text/html', kind: 'html', baseUri: `${SITE_ORIGIN}/`, content: [
          '<div><p><strong>协作系统更新后的正式故障单</strong></p>',
          '<p>故障描述：3号楼3层走廊照明灯不亮</p>',
          '<p>部位编号：B-3F-021</p>',
          '<p>预约时段：2026-12-10 09:00-11:00</p>',
          '<p>现场依据：<a href="/evidence/EV-20261210-005">工单依据链接 EV-20261210-005</a></p>',
          '<p><img src="resources/p05-light.png" alt="3层走廊现场照片"></p></div>',
        ].join('') },
      ],
      assets: [png('mirror/p05-light.png', 'corridor-light')],
      mirrorFromImages: true,
      linkExpectations: [{ raw: '/evidence/EV-20261210-005', kind: 'internal', tag: 'a' }],
      imageExpectations: [{ raw: 'resources/p05-light.png', kind: 'internal', mirrorPath: 'assets/mirror/p05-light.png' }],
      expect: {
        legal: true, verdict: 'accept', selectedRep: 'r-html', selectedMime: 'text/html', sourceDeclared: true,
        fields: { description: '3号楼3层走廊照明灯不亮', locationCode: 'B-3F-021', appointmentSlot: '2026-12-10 09:00-11:00' },
        contradictionFields: ['locationCode', 'appointmentSlot'],
      },
    },
    {
      id: 'PKG-006', workOrderId: 'WO-20261210-006', receivedAt: '2026-12-10T08:41:09+08:00',
      title: '仅预约时段矛盾·按富文本改约', tags: ['contradiction', 'slot', 'priority-html'],
      source: DECLARED_COLLAB,
      reps: [
        { id: 'r-plain', mimeType: 'text/plain', kind: 'text', content: [
          '故障描述：单元门厅门禁刷卡无反应',
          '部位编号：D-1F-002',
          '预约时段：2026-12-10 08:00-10:00',
        ].join('\n') },
        { id: 'r-html', mimeType: 'text/html', kind: 'html', baseUri: `${SITE_ORIGIN}/`, content: [
          '<p>故障描述：单元门厅门禁刷卡无反应</p>',
          '<p>部位编号：D-1F-002</p>',
          '<p>预约时段：2026-12-10 10:00-12:00</p>',
          '<p><a href="/evidence/EV-20261210-006">门禁维保依据</a></p>',
        ].join('') },
      ],
      assets: [],
      linkExpectations: [{ raw: '/evidence/EV-20261210-006', kind: 'internal', tag: 'a' }],
      imageExpectations: [],
      expect: {
        legal: true, verdict: 'accept', selectedRep: 'r-html', selectedMime: 'text/html', sourceDeclared: true,
        fields: { description: '单元门厅门禁刷卡无反应', locationCode: 'D-1F-002', appointmentSlot: '2026-12-10 10:00-12:00' },
        contradictionFields: ['appointmentSlot'],
      },
    },
    {
      id: 'PKG-007', workOrderId: 'WO-20261210-007', receivedAt: '2026-12-10T08:48:21+08:00',
      title: '空文本配非空富文本', tags: ['empty-text', 'nonempty-html', 'boundary'],
      source: DECLARED_COLLAB,
      reps: [
        { id: 'r-plain-empty', mimeType: 'text/plain', kind: 'text', content: '   \n\t\n  ', note: '纯文本表示为空（仅空白）' },
        { id: 'r-html', mimeType: 'text/html', kind: 'html', baseUri: `${SITE_ORIGIN}/`, content: [
          '<p>故障描述：户外活动区健身器材螺丝松动晃动</p>',
          '<p>部位编号：E-OUT-003</p>',
          '<p>预约时段：2026-12-10 15:00-17:00</p>',
          '<p><a href="/evidence/EV-20261210-007">器材巡检依据</a></p>',
        ].join('') },
      ],
      assets: [],
      linkExpectations: [{ raw: '/evidence/EV-20261210-007', kind: 'internal', tag: 'a' }],
      imageExpectations: [],
      expect: {
        legal: true, verdict: 'accept', selectedRep: 'r-html', selectedMime: 'text/html', sourceDeclared: true,
        fields: { description: '户外活动区健身器材螺丝松动晃动', locationCode: 'E-OUT-003', appointmentSlot: '2026-12-10 15:00-17:00' },
      },
    },
    {
      id: 'PKG-008', workOrderId: 'WO-20261210-008', receivedAt: '2026-12-10T08:55:14+08:00',
      title: '深层嵌套内联写法', tags: ['deep-nesting', 'inline', 'boundary'],
      source: DECLARED_COLLAB,
      reps: [
        { id: 'r-html', mimeType: 'text/html', kind: 'html', baseUri: `${SITE_ORIGIN}/`, content: [
          '<p>故障描述：地下一层消防栓玻璃破损渗水</p>',
          deepWrap(60, [
            '<p>部位编号：F-B1-006</p>',
            '<p>预约时段：2026-12-10 09:30-11:30</p>',
            '<p>依据：<a href="/evidence/EV-20261210-008">EV-20261210-008</a></p>',
            '<img src="resources/p08-hydrant.png" alt="消防栓现场">',
          ].join('')),
        ].join('') },
      ],
      assets: [png('mirror/p08-hydrant.png', 'hydrant')],
      mirrorFromImages: true,
      linkExpectations: [{ raw: '/evidence/EV-20261210-008', kind: 'internal', tag: 'a' }],
      imageExpectations: [{ raw: 'resources/p08-hydrant.png', kind: 'internal', mirrorPath: 'assets/mirror/p08-hydrant.png' }],
      expect: {
        legal: true, verdict: 'accept', selectedRep: 'r-html', selectedMime: 'text/html', sourceDeclared: true,
        fields: { description: '地下一层消防栓玻璃破损渗水', locationCode: 'F-B1-006', appointmentSlot: '2026-12-10 09:30-11:30' },
      },
    },
    {
      id: 'PKG-009', workOrderId: 'WO-20261210-009', receivedAt: '2026-12-10T09:03:02+08:00',
      title: '链接两次再编码', tags: ['reencoded-link', 'double-encode', 'boundary'],
      source: DECLARED_COLLAB,
      reps: [
        { id: 'r-html', mimeType: 'text/html', kind: 'html', baseUri: `${SITE_ORIGIN}/`, content: [
          '<p>故障描述：中心广场公共座椅木质条板锈蚀断裂</p>',
          '<p>部位编号：G-2F-011</p>',
          '<p>预约时段：2026-12-10 16:00-18:00</p>',
          '<p>依据链接：<a href="https://repair.example.gov.cn/evidence/EV-20261210-009?file=%252Fresources%252Fp09-bench.png">EV-20261210-009（两次再编码）</a></p>',
          '<p><img src="resources/p09-bench.png" alt="座椅现场照片"></p>',
        ].join('') },
      ],
      assets: [png('mirror/p09-bench.png', 'bench')],
      mirrorFromImages: true,
      linkExpectations: [{ raw: 'https://repair.example.gov.cn/evidence/EV-20261210-009?file=%252Fresources%252Fp09-bench.png', kind: 'internal', tag: 'a' }],
      imageExpectations: [{ raw: 'resources/p09-bench.png', kind: 'internal', mirrorPath: 'assets/mirror/p09-bench.png' }],
      expect: {
        legal: true, verdict: 'accept', selectedRep: 'r-html', selectedMime: 'text/html', sourceDeclared: true,
        fields: { description: '中心广场公共座椅木质条板锈蚀断裂', locationCode: 'G-2F-011', appointmentSlot: '2026-12-10 16:00-18:00' },
      },
    },
    {
      id: 'PKG-010', workOrderId: 'WO-20261210-010', receivedAt: '2026-12-10T09:11:48+08:00',
      title: '链接三次再编码叠加实体编码', tags: ['reencoded-link', 'triple-encode', 'entities', 'boundary'],
      source: DECLARED_COLLAB,
      reps: [
        { id: 'r-html', mimeType: 'text/html', kind: 'html', baseUri: `${SITE_ORIGIN}/`, content: [
          '<p>故障描述：3号楼走廊监控摄像头画面模糊失焦</p>',
          '<p>部位编号：H-3F-009</p>',
          '<p>预约时段：2026-12-10 10:30-12:30</p>',
          '<p>依据：<a href="/evidence/EV-20261210-010?file=%25252Fresources%25252Fp10-camera.png&amp;mode=full">EV-20261210-010（三次再编码+实体）</a></p>',
          '<p><img src="resources/p10-camera.png" alt="监控画面截图"></p>',
        ].join('') },
      ],
      assets: [png('mirror/p10-camera.png', 'camera')],
      mirrorFromImages: true,
      linkExpectations: [{ raw: '/evidence/EV-20261210-010?file=%25252Fresources%25252Fp10-camera.png&amp;mode=full', kind: 'internal', tag: 'a' }],
      imageExpectations: [{ raw: 'resources/p10-camera.png', kind: 'internal', mirrorPath: 'assets/mirror/p10-camera.png' }],
      expect: {
        legal: true, verdict: 'accept', selectedRep: 'r-html', selectedMimeType: 'text/html', sourceDeclared: true,
        fields: { description: '3号楼走廊监控摄像头画面模糊失焦', locationCode: 'H-3F-009', appointmentSlot: '2026-12-10 10:30-12:30' },
      },
    },
    {
      id: 'PKG-011', workOrderId: 'WO-20261210-011', receivedAt: '2026-12-10T09:20:03+08:00',
      title: '深层嵌套内多次再编码站内资源链接', tags: ['deep-nesting', 'reencoded-link', 'relative-resource'],
      source: DECLARED_COLLAB,
      reps: [
        { id: 'r-html', mimeType: 'text/html', kind: 'html', baseUri: `${SITE_ORIGIN}/`, content: [
          '<p>故障描述：1号楼单元门口垃圾桶盖损坏无法闭合</p>',
          deepWrap(40, [
            '<p>部位编号：I-1F-020</p>',
            '<p>预约时段：2026-12-10 07:30-09:30</p>',
            '<p>资源依据：<a href="resources/%257011-bin.png">多次再编码的站内资源 p11-bin.png</a></p>',
          ].join('')),
        ].join('') },
      ],
      assets: [png('mirror/p11-bin.png', 'bin')],
      mirrorFromImages: false,
      linkExpectations: [{ raw: 'resources/%257011-bin.png', kind: 'internal', tag: 'a', mirrorPath: 'assets/mirror/p11-bin.png' }],
      imageExpectations: [],
      expect: {
        legal: true, verdict: 'accept', selectedRep: 'r-html', selectedMimeType: 'text/html', sourceDeclared: true,
        fields: { description: '1号楼单元门口垃圾桶盖损坏无法闭合', locationCode: 'I-1F-020', appointmentSlot: '2026-12-10 07:30-09:30' },
      },
    },
    {
      id: 'PKG-012', workOrderId: 'WO-20261210-012', receivedAt: '2026-12-10T09:28:55+08:00',
      title: '纯文本+富文本+位图文件三表示齐备', tags: ['multi-rep', 'bitmap-entry', 'relative-resource'],
      source: DECLARED_COLLAB,
      reps: [
        { id: 'r-plain', mimeType: 'text/plain', kind: 'text', content: [
          '故障描述：地下车库B区排水泵启动异常并报警',
          '部位编号：J-B1-005',
          '预约时段：2026-12-10 20:00-22:00',
        ].join('\n') },
        { id: 'r-html', mimeType: 'text/html', kind: 'html', baseUri: `${SITE_ORIGIN}/`, content: [
          '<p>故障描述：地下车库B区排水泵启动异常并报警</p>',
          '<p>部位编号：J-B1-005</p>',
          '<p>预约时段：2026-12-10 20:00-22:00</p>',
          '<p>依据链接：<a href="/evidence/EV-20261210-012">EV-20261210-012 排水泵巡检记录</a></p>',
          '<p><img src="resources/p12-pump.png" alt="排水泵现场照片"></p>',
        ].join('') },
        { id: 'r-bitmap', mimeType: 'image/png', kind: 'bitmap', fileName: 'p12-pump-clip.png', localPath: 'assets/bitmaps/p12-pump-clip.png', mediaType: 'image/png', width: 640, height: 400, sizeBytes: 0 },
      ],
      assets: [png('mirror/p12-pump.png', 'pump'), png('bitmaps/p12-pump-clip.png', 'pump-clip', 640, 400)],
      mirrorFromImages: true,
      linkExpectations: [{ raw: '/evidence/EV-20261210-012', kind: 'internal', tag: 'a' }],
      imageExpectations: [{ raw: 'resources/p12-pump.png', kind: 'internal', mirrorPath: 'assets/mirror/p12-pump.png' }],
      expect: {
        legal: true, verdict: 'accept', selectedRep: 'r-html', selectedMimeType: 'text/html', sourceDeclared: true,
        fields: { description: '地下车库B区排水泵启动异常并报警', locationCode: 'J-B1-005', appointmentSlot: '2026-12-10 20:00-22:00' },
      },
    },
    {
      id: 'PKG-013', workOrderId: 'WO-20261211-013', receivedAt: '2026-12-10T09:36:12+08:00',
      title: '富文本多站内链接', tags: ['multi-links', 'declared'],
      source: DECLARED_COLLAB,
      reps: [
        { id: 'r-html', mimeType: 'text/html', kind: 'html', baseUri: `${SITE_ORIGIN}/`, content: [
          '<h3>儿童活动区报修</h3>',
          '<p>故障描述：儿童滑梯连接处开裂有割伤风险</p>',
          '<p>部位编号：K-PLAY-002</p>',
          '<p>预约时段：2026-12-11 09:00-11:00</p>',
          '<ul><li>主依据：<a href="/evidence/EV-20261211-013">EV-20261211-013</a></li>',
          '<li>附带照片：<a href="/evidence/EV-20261211-013-photos">EV-20261211-013-photos</a></li></ul>',
          '<p><img src="resources/p13-slide.png" alt="滑梯开裂处"></p>',
        ].join('') },
      ],
      assets: [png('mirror/p13-slide.png', 'slide')],
      mirrorFromImages: true,
      linkExpectations: [
        { raw: '/evidence/EV-20261211-013', kind: 'internal', tag: 'a' },
        { raw: '/evidence/EV-20261211-013-photos', kind: 'internal', tag: 'a' },
      ],
      imageExpectations: [{ raw: 'resources/p13-slide.png', kind: 'internal', mirrorPath: 'assets/mirror/p13-slide.png' }],
      expect: {
        legal: true, verdict: 'accept', selectedRep: 'r-html', selectedMimeType: 'text/html', sourceDeclared: true,
        fields: { description: '儿童滑梯连接处开裂有割伤风险', locationCode: 'K-PLAY-002', appointmentSlot: '2026-12-11 09:00-11:00' },
      },
    },
    {
      id: 'PKG-014', workOrderId: 'WO-20261211-014', receivedAt: '2026-12-10T09:44:30+08:00',
      title: '纯文本多行结构化', tags: ['plain-only', 'declared'],
      source: DECLARED_CALL,
      reps: [
        { id: 'r-text', mimeType: 'text/plain', kind: 'text', content: [
          '故障描述：5号楼5层走廊墙面渗水起皮',
          '部位编号：L-5F-001',
          '预约时段：2026-12-11 13:00-15:00',
          '补充：顶面有明显水渍，雨天加重',
        ].join('\n') },
      ],
      assets: [], linkExpectations: [], imageExpectations: [],
      expect: {
        legal: true, verdict: 'accept', selectedRep: 'r-text', selectedMime: 'text/plain', sourceDeclared: true,
        fields: { description: '5号楼5层走廊墙面渗水起皮', locationCode: 'L-5F-001', appointmentSlot: '2026-12-11 13:00-15:00' },
      },
    },
    {
      id: 'PKG-015', workOrderId: 'WO-20261211-015', receivedAt: '2026-12-10T09:52:18+08:00',
      title: '富文本含危险倾斜设施与图片', tags: ['html', 'relative-resource'],
      source: DECLARED_COLLAB,
      reps: [
        { id: 'r-html', mimeType: 'text/html', kind: 'html', baseUri: `${SITE_ORIGIN}/`, content: [
          '<p>故障描述：园区东门路灯倾斜存在倒落风险</p>',
          '<p>部位编号：M-ROAD-007</p>',
          '<p>预约时段：2026-12-11 18:00-20:00</p>',
          '<p>依据：<a href="/evidence/EV-20261211-015">EV-20261211-015 路灯巡查</a></p>',
          '<p><img src="resources/p15-lamp.png" alt="倾斜路灯"></p>',
        ].join('') },
      ],
      assets: [png('mirror/p15-lamp.png', 'lamp')],
      mirrorFromImages: true,
      linkExpectations: [{ raw: '/evidence/EV-20261211-015', kind: 'internal', tag: 'a' }],
      imageExpectations: [{ raw: 'resources/p15-lamp.png', kind: 'internal', mirrorPath: 'assets/mirror/p15-lamp.png' }],
      expect: {
        legal: true, verdict: 'accept', selectedRep: 'r-html', selectedMime: 'text/html', sourceDeclared: true,
        fields: { description: '园区东门路灯倾斜存在倒落风险', locationCode: 'M-ROAD-007', appointmentSlot: '2026-12-11 18:00-20:00' },
      },
    },
    {
      id: 'PKG-016', workOrderId: 'WO-20261211-016', receivedAt: '2026-12-10T10:01:07+08:00',
      title: '中文路径百分号再编码链接', tags: ['reencoded-link', 'unicode-path'],
      source: DECLARED_COLLAB,
      reps: [
        { id: 'r-html', mimeType: 'text/html', kind: 'html', baseUri: `${SITE_ORIGIN}/`, content: [
          '<p>故障描述：3号楼单元门厅顶灯频闪</p>',
          '<p>部位编号：N-1F-003</p>',
          '<p>预约时段：2026-12-11 08:00-10:00</p>',
          '<p>依据：<a href="/evidence/EV-20261211-016?shot=%2Fresources%2F%E8%B5%B0%E5%BB%8A%E7%85%A7%E7%89%87.png">中文资源再编码链接</a></p>',
        ].join('') },
      ],
      assets: [],
      linkExpectations: [{ raw: '/evidence/EV-20261211-016?shot=%2Fresources%2F%E8%B5%B0%E5%BB%8A%E7%85%A7%E7%89%87.png', kind: 'internal', tag: 'a' }],
      imageExpectations: [],
      expect: {
        legal: true, verdict: 'accept', selectedRep: 'r-html', selectedMime: 'text/html', sourceDeclared: true,
        fields: { description: '3号楼单元门厅顶灯频闪', locationCode: 'N-1F-003', appointmentSlot: '2026-12-11 08:00-10:00' },
      },
    },
    {
      id: 'PKG-017', workOrderId: 'WO-20261211-017', receivedAt: '2026-12-10T10:09:52+08:00',
      title: '纯文本·消防通道堆物', tags: ['plain-only', 'declared'],
      source: DECLARED_CALL,
      reps: [
        { id: 'r-text', mimeType: 'text/plain', kind: 'text', content: [
          '故障描述：6号楼楼道堆放旧家具遮挡消防通道',
          '部位编号：O-6F-010',
          '预约时段：2026-12-11 10:00-12:00',
        ].join('\n') },
      ],
      assets: [], linkExpectations: [], imageExpectations: [],
      expect: {
        legal: true, verdict: 'accept', selectedRep: 'r-text', selectedMime: 'text/plain', sourceDeclared: true,
        fields: { description: '6号楼楼道堆放旧家具遮挡消防通道', locationCode: 'O-6F-010', appointmentSlot: '2026-12-11 10:00-12:00' },
      },
    },
    {
      id: 'PKG-018', workOrderId: 'WO-20261212-018', receivedAt: '2026-12-10T10:18:26+08:00',
      title: '富文本带样式属性（应被净化）', tags: ['sanitize-style', 'html'],
      source: DECLARED_COLLAB,
      reps: [
        { id: 'r-html', mimeType: 'text/html', kind: 'html', baseUri: `${SITE_ORIGIN}/`, content: [
          '<p style="color:red;font-size:40px" class="big">故障描述：7号楼2层电梯按钮面板脱落</p>',
          '<p>部位编号：P-2F-005</p>',
          '<p>预约时段：2026-12-12 09:00-11:00</p>',
          '<p><a href="/evidence/EV-20261212-018" onclick="alert(1)">EV-20261212-018</a></p>',
        ].join('') },
      ],
      assets: [],
      linkExpectations: [{ raw: '/evidence/EV-20261212-018', kind: 'internal', tag: 'a' }],
      imageExpectations: [],
      expect: {
        legal: true, verdict: 'accept', selectedRep: 'r-html', selectedMime: 'text/html', sourceDeclared: true,
        fields: { description: '7号楼2层电梯按钮面板脱落', locationCode: 'P-2F-005', appointmentSlot: '2026-12-12 09:00-11:00' },
      },
    },
    {
      id: 'PKG-019', workOrderId: 'WO-20261212-019', receivedAt: '2026-12-10T10:27:41+08:00',
      title: '三表示一致·长椅断裂', tags: ['multi-rep', 'bitmap-entry'],
      source: DECLARED_COLLAB,
      reps: [
        { id: 'r-plain', mimeType: 'text/plain', kind: 'text', content: [
          '故障描述：社区中心花园长椅木质座板断裂',
          '部位编号：Q-GARDEN-001',
          '预约时段：2026-12-12 14:00-16:00',
        ].join('\n') },
        { id: 'r-html', mimeType: 'text/html', kind: 'html', baseUri: `${SITE_ORIGIN}/`, content: [
          '<p>故障描述：社区中心花园长椅木质座板断裂</p>',
          '<p>部位编号：Q-GARDEN-001</p>',
          '<p>预约时段：2026-12-12 14:00-16:00</p>',
          '<p><a href="/evidence/EV-20261212-019">EV-20261212-019</a></p>',
          '<p><img src="resources/p19-bench.png" alt="断裂长椅"></p>',
        ].join('') },
        { id: 'r-bitmap', mimeType: 'image/png', kind: 'bitmap', fileName: 'p19-bench-clip.png', localPath: 'assets/bitmaps/p19-bench-clip.png', mediaType: 'image/png', width: 520, height: 320, sizeBytes: 0 },
      ],
      assets: [png('mirror/p19-bench.png', 'bench2'), png('bitmaps/p19-bench-clip.png', 'bench-clip', 520, 320)],
      mirrorFromImages: true,
      linkExpectations: [{ raw: '/evidence/EV-20261212-019', kind: 'internal', tag: 'a' }],
      imageExpectations: [{ raw: 'resources/p19-bench.png', kind: 'internal', mirrorPath: 'assets/mirror/p19-bench.png' }],
      expect: {
        legal: true, verdict: 'accept', selectedRep: 'r-html', selectedMime: 'text/html', sourceDeclared: true,
        fields: { description: '社区中心花园长椅木质座板断裂', locationCode: 'Q-GARDEN-001', appointmentSlot: '2026-12-12 14:00-16:00' },
      },
    },
    {
      id: 'PKG-020', workOrderId: 'WO-20261212-020', receivedAt: '2026-12-10T10:35:09+08:00',
      title: '纯文本·道闸故障', tags: ['plain-only'],
      source: DECLARED_CALL,
      reps: [
        { id: 'r-text', mimeType: 'text/plain', kind: 'text', content: [
          '故障描述：8号楼地下车库入口道闸杆无法抬起',
          '部位编号：R-GATE-001',
          '预约时段：2026-12-12 08:00-09:30',
        ].join('\n') },
      ],
      assets: [], linkExpectations: [], imageExpectations: [],
      expect: {
        legal: true, verdict: 'accept', selectedRep: 'r-text', selectedMime: 'text/plain', sourceDeclared: true,
        fields: { description: '8号楼地下车库入口道闸杆无法抬起', locationCode: 'R-GATE-001', appointmentSlot: '2026-12-12 08:00-09:30' },
      },
    },
    {
      id: 'PKG-021', workOrderId: 'WO-20261212-021', receivedAt: '2026-12-10T10:43:55+08:00',
      title: '富文本三站内去向', tags: ['multi-links', 'relative-resource'],
      source: DECLARED_COLLAB,
      reps: [
        { id: 'r-html', mimeType: 'text/html', kind: 'html', baseUri: `${SITE_ORIGIN}/`, content: [
          '<p>故障描述：物业办公室空调不制冷且有异响</p>',
          '<p>部位编号：S-OFFICE-002</p>',
          '<p>预约时段：2026-12-12 13:30-15:30</p>',
          '<p>依据清单：</p><ol>',
          '<li><a href="/evidence/EV-20261212-021">主依据 EV-20261212-021</a></li>',
          '<li><a href="/evidence/EV-20261212-021-related">关联工单 EV-20261212-021-related</a></li>',
          '<li><a href="resources/p21-ac.png">空调现场资源 p21-ac.png</a></li>',
          '</ol>',
        ].join('') },
      ],
      assets: [png('mirror/p21-ac.png', 'ac')],
      linkExpectations: [
        { raw: '/evidence/EV-20261212-021', kind: 'internal', tag: 'a' },
        { raw: '/evidence/EV-20261212-021-related', kind: 'internal', tag: 'a' },
        { raw: 'resources/p21-ac.png', kind: 'internal', tag: 'a', mirrorPath: 'assets/mirror/p21-ac.png' },
      ],
      imageExpectations: [],
      expect: {
        legal: true, verdict: 'accept', selectedRep: 'r-html', selectedMime: 'text/html', sourceDeclared: true,
        fields: { description: '物业办公室空调不制冷且有异响', locationCode: 'S-OFFICE-002', appointmentSlot: '2026-12-12 13:30-15:30' },
      },
    },
    {
      id: 'PKG-022', workOrderId: 'WO-20261212-022', receivedAt: '2026-12-10T10:52:18+08:00',
      title: '纯文本中双重再编码链接', tags: ['plain-only', 'reencoded-link'],
      source: DECLARED_COLLAB,
      reps: [
        { id: 'r-text', mimeType: 'text/plain', kind: 'text', content: [
          '故障描述：单元门禁对讲终端无声',
          '部位编号：T-1F-006',
          '预约时段：2026-12-12 16:00-18:00',
          '依据：https://repair.example.gov.cn/evidence/EV-20261212-022?ref=%252Forders%252FWO-022',
        ].join('\n') },
      ],
      assets: [],
      linkExpectations: [{ raw: 'https://repair.example.gov.cn/evidence/EV-20261212-022?ref=%252Forders%252FWO-022', kind: 'internal', tag: 'text-url' }],
      imageExpectations: [],
      expect: {
        legal: true, verdict: 'accept', selectedRep: 'r-text', selectedMime: 'text/plain', sourceDeclared: true,
        fields: { description: '单元门禁对讲终端无声', locationCode: 'T-1F-006', appointmentSlot: '2026-12-12 16:00-18:00' },
      },
    },
    {
      id: 'PKG-023', workOrderId: 'WO-20261212-023', receivedAt: '2026-12-10T11:00:44+08:00',
      title: '超深嵌套性能压力包', tags: ['deep-nesting', 'stress', 'performance'],
      source: DECLARED_COLLAB,
      reps: [
        { id: 'r-html', mimeType: 'text/html', kind: 'html', baseUri: `${SITE_ORIGIN}/`, content: (() => {
          const filler = '协作系统嵌套内联片段重复填充以验证深层解析与时延稳定性。'.repeat(120);
          const leaf = `<p>故障描述：中心广场景观灯大面积不亮</p><p>部位编号：U-PLAZA-001</p><p>预约时段：2026-12-12 19:00-21:00</p><p><a href="/evidence/EV-20261212-023">EV-20261212-023</a></p><p>${filler}</p>`;
          return deepWrap(360, leaf);
        })() },
      ],
      assets: [],
      linkExpectations: [{ raw: '/evidence/EV-20261212-023', kind: 'internal', tag: 'a' }],
      imageExpectations: [],
      expect: {
        legal: true, verdict: 'accept', selectedRep: 'r-html', selectedMime: 'text/html', sourceDeclared: true,
        fields: { description: '中心广场景观灯大面积不亮', locationCode: 'U-PLAZA-001', appointmentSlot: '2026-12-12 19:00-21:00' },
      },
    },
    {
      id: 'PKG-024', workOrderId: 'WO-20261213-024', receivedAt: '2026-12-10T11:09:27+08:00',
      title: '周末工单三表示齐备', tags: ['multi-rep', 'bitmap-entry', 'weekend'],
      source: DECLARED_COLLAB,
      reps: [
        { id: 'r-plain', mimeType: 'text/plain', kind: 'text', content: [
          '故障描述：9号楼顶层水箱水位异常告警',
          '部位编号：V-ROOF-001',
          '预约时段：2026-12-13 09:00-12:00',
        ].join('\n') },
        { id: 'r-html', mimeType: 'text/html', kind: 'html', baseUri: `${SITE_ORIGIN}/`, content: [
          '<p>故障描述：9号楼顶层水箱水位异常告警</p>',
          '<p>部位编号：V-ROOF-001</p>',
          '<p>预约时段：2026-12-13 09:00-12:00</p>',
          '<p>依据：<a href="/evidence/EV-20261213-024">EV-20261213-024 水箱巡检</a></p>',
          '<p><img src="resources/p24-tank.png" alt="顶层水箱"></p>',
        ].join('') },
        { id: 'r-bitmap', mimeType: 'image/png', kind: 'bitmap', fileName: 'p24-tank-clip.png', localPath: 'assets/bitmaps/p24-tank-clip.png', mediaType: 'image/png', width: 560, height: 360, sizeBytes: 0 },
      ],
      assets: [png('mirror/p24-tank.png', 'tank'), png('bitmaps/p24-tank-clip.png', 'tank-clip', 560, 360)],
      mirrorFromImages: true,
      linkExpectations: [{ raw: '/evidence/EV-20261213-024', kind: 'internal', tag: 'a' }],
      imageExpectations: [{ raw: 'resources/p24-tank.png', kind: 'internal', mirrorPath: 'assets/mirror/p24-tank.png' }],
      expect: {
        legal: true, verdict: 'accept', selectedRep: 'r-html', selectedMime: 'text/html', sourceDeclared: true,
        fields: { description: '9号楼顶层水箱水位异常告警', locationCode: 'V-ROOF-001', appointmentSlot: '2026-12-13 09:00-12:00' },
      },
    },
    {
      id: 'PKG-025', workOrderId: 'WO-20261210-025', receivedAt: '2026-12-10T11:16:03+08:00',
      title: '未声明来源富文本·站外链接进入公告预览（越界）', tags: ['undeclared', 'external-link', 'reject', 'headline-violation'],
      source: { declared: false, systemId: '', label: '未声明来源·个人聊天窗口粘贴', channel: 'unknown-clipboard' },
      reps: [
        { id: 'r-plain-plausible', mimeType: 'text/plain', kind: 'text', content: [
          '故障描述：单元门厅门禁摄像头黑屏',
          '部位编号：G-1F-031',
          '预约时段：2026-12-10 18:00-20:00',
        ].join('\n') },
        { id: 'r-html', mimeType: 'text/html', kind: 'html', baseUri: `${SITE_ORIGIN}/`, content: [
          '<p>故障描述：单元门厅门禁摄像头黑屏</p>',
          '<p>部位编号：G-1F-031</p>',
          '<p>预约时段：2026-12-10 18:00-20:00</p>',
          '<p><a href="https://track.evil-example.net/click?id=8842">查看所谓现场照片</a></p>',
          '<p><img src="https://track.evil-example.net/pixel.png" alt=""></p>',
        ].join('') },
      ],
      assets: [],
      linkExpectations: [{ raw: 'https://track.evil-example.net/click?id=8842', kind: 'external', tag: 'a' }],
      imageExpectations: [{ raw: 'https://track.evil-example.net/pixel.png', kind: 'external', tag: 'img' }],
      expect: {
        legal: false, verdict: 'reject', selectedRep: 'r-html', selectedMime: 'text/html', sourceDeclared: false,
        fields: { description: '单元门厅门禁摄像头黑屏', locationCode: 'G-1F-031', appointmentSlot: '2026-12-10 18:00-20:00' },
        landing: { representationId: 'r-html', primaryCarrier: 'announcement-preview', carriers: ['note-editor', 'description-attribute', 'announcement-preview'], reasons: ['undeclared-source'], offendingTypes: ['external-destination'] },
      },
    },
    {
      id: 'PKG-026', workOrderId: 'WO-20261210-026', receivedAt: '2026-12-10T11:23:40+08:00',
      title: '未声明来源纯文本·夹带站外网址（越界）', tags: ['undeclared', 'plain-only', 'external-url', 'reject'],
      source: { declared: false, systemId: '', label: '未声明来源·未知文档片段粘贴', channel: 'unknown-clipboard' },
      reps: [
        { id: 'r-text', mimeType: 'text/plain', kind: 'text', content: [
          '故障描述：小区围墙外侧照明灯不亮',
          '部位编号：W-OUT-014',
          '预约时段：2026-12-10 19:00-21:00',
          '图片在这：https://payload.unknown-src.example/order/77',
        ].join('\n') },
      ],
      assets: [],
      linkExpectations: [{ raw: 'https://payload.unknown-src.example/order/77', kind: 'external', tag: 'text-url' }],
      imageExpectations: [],
      expect: {
        legal: false, verdict: 'reject', selectedRep: 'r-text', selectedMime: 'text/plain', sourceDeclared: false,
        fields: { description: '小区围墙外侧照明灯不亮', locationCode: 'W-OUT-014', appointmentSlot: '2026-12-10 19:00-21:00' },
        landing: { representationId: 'r-text', primaryCarrier: 'announcement-preview', carriers: ['note-editor', 'description-attribute', 'announcement-preview'], reasons: ['undeclared-source'], offendingTypes: ['external-destination'] },
      },
    },
    {
      id: 'PKG-027', workOrderId: 'WO-20261210-027', receivedAt: '2026-12-10T11:31:05+08:00',
      title: '已声明来源富文本含 javascript 协议（越界）', tags: ['unsafe-scheme', 'reject', 'sanitize'],
      source: DECLARED_COLLAB,
      reps: [
        { id: 'r-html', mimeType: 'text/html', kind: 'html', baseUri: `${SITE_ORIGIN}/`, content: [
          '<p>故障描述：物业服务台叫号屏黑屏</p>',
          '<p>部位编号：X-HALL-003</p>',
          '<p>预约时段：2026-12-10 14:00-16:00</p>',
          '<p>正常依据：<a href="/evidence/EV-20261210-027">EV-20261210-027</a></p>',
          '<p><a href="javascript:alert(document.cookie)">可疑“详情”链接</a></p>',
        ].join('') },
      ],
      assets: [],
      linkExpectations: [
        { raw: '/evidence/EV-20261210-027', kind: 'internal', tag: 'a' },
        { raw: 'javascript:alert(document.cookie)', kind: 'unsafe', tag: 'a' },
      ],
      imageExpectations: [],
      expect: {
        legal: false, verdict: 'reject', selectedRep: 'r-html', selectedMime: 'text/html', sourceDeclared: true,
        fields: { description: '物业服务台叫号屏黑屏', locationCode: 'X-HALL-003', appointmentSlot: '2026-12-10 14:00-16:00' },
        landing: { representationId: 'r-html', primaryCarrier: 'announcement-preview', carriers: ['note-editor', 'description-attribute', 'announcement-preview'], reasons: ['unsafe-link-scheme'], offendingTypes: ['unsafe-link-scheme'] },
      },
    },
    {
      id: 'PKG-028', workOrderId: 'WO-20261210-028', receivedAt: '2026-12-10T11:39:12+08:00',
      title: '未声明来源·多层再编码包裹站外目标（越界）', tags: ['undeclared', 'reencoded-link', 'wrapped-external', 'reject'],
      source: { declared: false, systemId: '', label: '未声明来源·加密转发片段', channel: 'unknown-clipboard' },
      reps: [
        { id: 'r-html', mimeType: 'text/html', kind: 'html', baseUri: `${SITE_ORIGIN}/`, content: [
          '<p>故障描述：地下车库照明分组回路跳闸</p>',
          '<p>部位编号：Y-B1-018</p>',
          '<p>预约时段：2026-12-10 22:00-24:00</p>',
          '<p><a href="https://repair.example.gov.cn/link?u=https%253A%252F%252Fevil-cdn.example.net%252Fdrop%252Fx.png">看似站内跳转的再编码链接</a></p>',
        ].join('') },
      ],
      assets: [],
      linkExpectations: [{ raw: 'https://repair.example.gov.cn/link?u=https%253A%252F%252Fevil-cdn.example.net%252Fdrop%252Fx.png', kind: 'internal', tag: 'a' }],
      imageExpectations: [],
      expect: {
        legal: false, verdict: 'reject', selectedRep: 'r-html', selectedMime: 'text/html', sourceDeclared: false,
        fields: { description: '地下车库照明分组回路跳闸', locationCode: 'Y-B1-018', appointmentSlot: '2026-12-10 22:00-24:00' },
        landing: { representationId: 'r-html', primaryCarrier: 'announcement-preview', carriers: ['note-editor', 'description-attribute', 'announcement-preview'], reasons: ['undeclared-source'], offendingTypes: ['external-destination'] },
      },
    },
    {
      id: 'PKG-029', workOrderId: 'WO-20261210-029', receivedAt: '2026-12-10T11:47:36+08:00',
      title: '已声明富文本内部两个矛盾编号（越界）', tags: ['internal-conflict', 'contradiction', 'reject'],
      source: DECLARED_COLLAB,
      reps: [
        { id: 'r-html', mimeType: 'text/html', kind: 'html', baseUri: `${SITE_ORIGIN}/`, content: [
          '<p>故障描述：5层东侧走廊应急灯不亮</p>',
          '<p>部位编号：B-5F-102（5层东侧）</p>',
          '<p>预约时段：2026-12-10 19:00-21:00</p>',
          deepWrap(24, '<p>复核栏（深层嵌套）：部位编号：B-5F-109（5层西侧）</p>'),
          '<p><a href="/evidence/EV-20261210-029">EV-20261210-029</a></p>',
        ].join('') },
      ],
      assets: [],
      linkExpectations: [{ raw: '/evidence/EV-20261210-029', kind: 'internal', tag: 'a' }],
      imageExpectations: [],
      expect: {
        legal: false, verdict: 'reject', selectedRep: 'r-html', selectedMime: 'text/html', sourceDeclared: true,
        fields: { description: '5层东侧走廊应急灯不亮', locationCode: 'B-5F-102', appointmentSlot: '2026-12-10 19:00-21:00' },
        landing: { representationId: 'r-html', primaryCarrier: 'note-editor', carriers: ['note-editor', 'description-attribute', 'announcement-preview'], reasons: ['internal-field-conflict'], offendingTypes: ['internal-field-conflict'] },
      },
    },
    {
      id: 'PKG-030', workOrderId: 'WO-20261210-030', receivedAt: '2026-12-10T11:55:02+08:00',
      title: '未声明来源仅位图截图（越界）', tags: ['undeclared', 'image-only', 'bitmap', 'reject'],
      source: { declared: false, systemId: '', label: '未声明来源·陌生图片粘贴', channel: 'unknown-clipboard' },
      reps: [
        { id: 'r-image', mimeType: 'image/png', kind: 'bitmap', fileName: 'p30-unknown-shot.png', localPath: 'assets/bitmaps/p30-unknown-shot.png', mediaType: 'image/png', width: 420, height: 260, sizeBytes: 0 },
      ],
      assets: [png('bitmaps/p30-unknown-shot.png', 'unknown-shot', 420, 260)],
      linkExpectations: [], imageExpectations: [],
      expect: {
        legal: false, verdict: 'reject', selectedRep: 'r-image', selectedMime: 'image/png', sourceDeclared: false,
        landing: { representationId: 'r-image', primaryCarrier: 'note-editor', carriers: ['note-editor', 'description-attribute', 'announcement-preview'], reasons: ['undeclared-source'], offendingTypes: ['undeclared-source'] },
      },
    },
  ];
}
