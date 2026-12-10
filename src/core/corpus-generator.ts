import type {
  CorpusManifest,
  FragmentBatch,
  FragmentReference,
  FragmentForm,
  PlantedIssueSeed,
  ReferenceCell,
  ReferenceRow,
  ReferenceFile,
} from './types.js';

export interface GeneratedCorpus {
  batch: FragmentBatch;
  reference: ReferenceFile;
  manifest: CorpusManifest;
}

type Segment =
  | { kind: 'text'; text: string }
  | { kind: 'link'; text: string; href: string }
  | { kind: 'br' }
  | { kind: 'hr' };

interface SpecCell {
  tag?: 'td' | 'th';
  role?: FragmentReference['rows'][number]['cells'][number]['role'];
  rowspan?: number;
  colspan?: number;
  className?: string;
  attrs?: Record<string, string>;
  segments: Segment[];
}

interface SpecRow {
  section?: 'thead' | 'tbody' | 'tfoot';
  label?: string;
  className?: string;
  commentsBefore?: string[];
  cells: SpecCell[];
}

interface GenealogySpec {
  id: string;
  lineageId: string;
  ancestorBranch: string;
  form: FragmentForm;
  columnOrder?: string[];
  tableAttrs?: Record<string, string>;
  commentsBefore?: string[];
  commentsAfter?: string[];
  standalone?: 'cell' | 'row';
  rows?: SpecRow[];
  categories: string[];
  duplicateGroup?: string;
  representativeOf?: string;
  plantedIssues?: PlantedIssueSeed[];
  rawHtml?: string;
  expectedVerdict?: 'accept' | 'reject';
}

function mulberry32(seed: number): () => number {
  let state = seed >>> 0;
  return () => {
    state += 0x6D2B79F5;
    let value = state;
    value = Math.imul(value ^ (value >>> 15), value | 1);
    value ^= value + Math.imul(value ^ (value >>> 7), value | 61);
    return ((value ^ (value >>> 14)) >>> 0) / 4294967296;
  };
}

const text = (value: string): Segment => ({ kind: 'text', text: value });
const link = (textValue: string, href: string): Segment => ({ kind: 'link', text: textValue, href });
const hr = (): Segment => ({ kind: 'hr' });

function escapeAttr(value: string): string {
  return value.replaceAll('&', '&amp;').replaceAll('"', '&quot;').replaceAll('<', '&lt;').replaceAll('>', '&gt;');
}

function renderSegments(segments: Segment[]): string {
  return segments.map((segment) => {
    if (segment.kind === 'text') {
      return segment.text.replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;');
    }
    if (segment.kind === 'br') return '<br>';
    if (segment.kind === 'hr') return '<hr>';
    return `<a href="${escapeAttr(segment.href)}" target="_blank" rel="noopener noreferrer">${segment.text.replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;')}</a>`;
  }).join('');
}

function sameTagOrdinal(cells: SpecCell[], index: number, tag: 'td' | 'th'): number {
  let ordinal = 0;
  for (let i = 0; i <= index; i += 1) {
    if ((cells[i].tag ?? 'td') === tag) ordinal += 1;
  }
  return ordinal;
}

function assignGrid(rows: SpecRow[]): Map<SpecCell, { row: number; col: number }> {
  const coordinates = new Map<SpecCell, { row: number; col: number }>();
  const activeSpans: number[] = [];
  rows.forEach((row, rowIndex) => {
    let column = 0;
    for (const cell of row.cells) {
      while (activeSpans[column] && activeSpans[column] > 0) column += 1;
      coordinates.set(cell, { row: rowIndex, col: column });
      const rowspan = cell.rowspan ?? 1;
      const colspan = cell.colspan ?? 1;
      for (let offset = 0; offset < colspan; offset += 1) activeSpans[column + offset] = rowspan;
      column += colspan;
    }
    for (let i = 0; i < activeSpans.length; i += 1) if (activeSpans[i] > 0) activeSpans[i] -= 1;
  });
  return coordinates;
}

function renderSpec(spec: GenealogySpec): { html: string; reference: FragmentReference } {
  if (spec.rawHtml !== undefined) {
    return {
      html: spec.rawHtml,
      reference: {
        fragmentId: spec.id,
        lineageId: spec.lineageId,
        ancestorBranch: spec.ancestorBranch,
        form: spec.form,
        expectedVerdict: 'reject',
        tablePath: 'table',
        rows: [],
        items: [],
        visibleTextUnion: [],
        linkTargets: [],
        plantedCategories: spec.categories,
      },
    };
  }

  const specRows = spec.rows ?? [];
  const coordinates = assignGrid(specRows);
  const referenceRows: ReferenceRow[] = [];
  const textItems: FragmentReference['items'] = [];
  const linkItems: FragmentReference['items'] = [];
  const visibleTextUnion = new Set<string>();
  const linkTargets = new Set<string>();
  let itemOrdinal = 0;

  specRows.forEach((row, globalRowIndex) => {
    const section = row.section ?? 'tbody';
    const sectionRows = specRows.filter((candidate) => (candidate.section ?? 'tbody') === section);
    const sectionRowOrdinal = sectionRows.indexOf(row) + 1;
    const rowSegment = `${section}:row-${String(globalRowIndex + 1).padStart(2, '0')}`;
    const rowPath = `table>${section}>tr:nth-of-type(${sectionRowOrdinal})`;
    const referenceCells: ReferenceCell[] = [];
    const theadCount = specRows.filter((candidate) => (candidate.section ?? 'tbody') === 'thead').length;
    const rowText = row.cells.map((cell) => cell.segments.map((segment) => (segment.kind === 'text' || segment.kind === 'link' ? segment.text : '')).join('')).join('');
    const resolvedRowLabel = row.label
      ?? (section === 'thead'
        ? (theadCount > 1 ? 'header-group-row' : 'header-group')
        : /footnote-separator|separator/.test(row.className ?? '') || row.cells.some((cell) => cell.segments.some((segment) => segment.kind === 'hr'))
          ? 'footnote-separator'
          : /footnote|注释|脚注/.test(row.className ?? '') || /^(注|脚注|注释)[：:]/.test(rowText)
            ? 'footnote'
            : row.cells.every((cell) => cell.segments.every((segment) => segment.kind === 'br' || segment.kind === 'hr' || (segment.kind === 'text' && segment.text.trim() === '')))
              ? 'empty-row'
              : 'lineage-row');

    row.cells.forEach((cell, cellIndex) => {
      const tag = cell.tag ?? 'td';
      const cellOrdinal = sameTagOrdinal(row.cells, cellIndex, tag);
      const cellPath = `${rowPath}>${tag}:nth-of-type(${cellOrdinal})`;
      const coordinate = coordinates.get(cell) ?? { row: globalRowIndex, col: cellIndex };
      const role = cell.role ?? (tag === 'th' ? 'header' : 'cell');
      const cellText = cell.segments.map((segment) => (segment.kind === 'text' || segment.kind === 'link' ? segment.text : '')).join('');
      referenceCells.push({
        cellOrdinal: cellIndex + 1,
        tag,
        cellPath,
        gridRow: coordinate.row,
        gridCol: coordinate.col,
        rowspan: cell.rowspan ?? 1,
        colspan: cell.colspan ?? 1,
        role,
        text: cellText,
        links: cell.segments.filter((segment): segment is Extract<Segment, { kind: 'link' }> => segment.kind === 'link').map((segment) => ({ text: segment.text, href: segment.href })),
      });

      for (const segment of cell.segments) {
        if (segment.kind === 'text' || segment.kind === 'link') {
          visibleTextUnion.add(segment.text);
          itemOrdinal += 1;
          const baseItem = {
            ordinal: itemOrdinal,
            rowIndex: globalRowIndex,
            rowSegment,
            rowLabel: resolvedRowLabel,
            cellOrdinal: cellIndex + 1,
            cellPath,
            gridRow: coordinate.row,
            gridCol: coordinate.col,
            rowspan: cell.rowspan ?? 1,
            colspan: cell.colspan ?? 1,
            role,
            ownerKey: `${spec.id}:${rowSegment}:cell-${cellIndex + 1}:grid-${coordinate.row}-${coordinate.col}`,
          };
          if (segment.kind === 'text') {
            textItems.push({ ...baseItem, kind: 'text', text: segment.text });
          } else {
            linkTargets.add(segment.href);
            textItems.push({ ...baseItem, kind: 'text', text: segment.text });
            itemOrdinal += 1;
            linkItems.push({ ...baseItem, ordinal: itemOrdinal, kind: 'link', text: segment.text, href: segment.href });
          }
        }
      }
    });

    referenceRows.push({
      section,
      rowIndex: globalRowIndex,
      rowSegment,
      rowLabel: resolvedRowLabel,
      domPath: rowPath,
      cells: referenceCells,
    });
  });

  const items = [...textItems, ...linkItems];
  const reference: FragmentReference = {
    fragmentId: spec.id,
    lineageId: spec.lineageId,
    ancestorBranch: spec.ancestorBranch,
    form: spec.form,
    expectedVerdict: spec.expectedVerdict ?? 'accept',
    tablePath: 'table',
    rows: referenceRows,
    items,
    visibleTextUnion: [...visibleTextUnion],
    linkTargets: [...linkTargets],
    plantedCategories: spec.categories,
  };

  const renderCell = (cell: SpecCell, cellIndex: number): string => {
    const tag = cell.tag ?? 'td';
    const attrs: string[] = [];
    if (cell.className) attrs.push(`class="${escapeAttr(cell.className)}"`);
    if (cell.role) attrs.push(`data-role="${cell.role}"`);
    if ((cell.rowspan ?? 1) > 1) attrs.push(`rowspan="${cell.rowspan}"`);
    if ((cell.colspan ?? 1) > 1) attrs.push(`colspan="${cell.colspan}"`);
    for (const [name, value] of Object.entries(cell.attrs ?? {})) attrs.push(`${name}="${escapeAttr(value)}"`);
    const attrText = attrs.length > 0 ? ` ${attrs.join(' ')}` : '';
    return `<${tag}${attrText} data-cell-index="${cellIndex + 1}">${renderSegments(cell.segments)}</${tag}>`;
  };

  const renderRow = (row: SpecRow): string => {
    const comments = (row.commentsBefore ?? []).map((comment) => `<!--${comment}-->`).join('');
    const classAttr = row.className ? ` class="${escapeAttr(row.className)}"` : '';
    const labelAttr = row.label ? ` data-row-label="${escapeAttr(row.label)}"` : '';
    return `${comments}<tr${classAttr}${labelAttr}>${row.cells.map(renderCell).join('')}</tr>`;
  };

  if (spec.standalone === 'cell') {
    return { html: renderCell(specRows[0].cells[0], 0), reference };
  }
  if (spec.standalone === 'row') {
    return { html: renderRow(specRows[0]), reference };
  }

  const tableAttrs = [
    'class="genealogy-fragment-table"',
    ...Object.entries(spec.tableAttrs ?? {}).map(([name, value]) => `${name}="${escapeAttr(value)}"`),
    spec.columnOrder ? `data-column-order="${spec.columnOrder.join(',')}"` : '',
  ].filter(Boolean).join(' ');
  const colGroup = spec.columnOrder
    ? `<colgroup>${spec.columnOrder.map((role) => `<col data-role="${role}">`).join('')}</colgroup>`
    : '';
  const sections = (['thead', 'tbody', 'tfoot'] as const).map((section) => {
    const rows = specRows.filter((row) => (row.section ?? 'tbody') === section);
    return rows.length > 0 ? `<${section}>${rows.map(renderRow).join('')}</${section}>` : '';
  }).join('');
  const before = (spec.commentsBefore ?? []).map((comment) => `<!--${comment}-->`).join('');
  const after = (spec.commentsAfter ?? []).map((comment) => `<!--${comment}-->`).join('');
  const html = `${before}<table ${tableAttrs}>${colGroup}${sections}</table>${after}`;
  return { html, reference };
}

const BRANCHES = [
  '清河张氏·北支·长房',
  '清河张氏·南支·二房',
  '陇西李氏·西支·三房',
  '太原王氏·东支·长房',
  '颍川陈氏·南支·二房',
  '彭城刘氏·北支·四房',
];
const GENERATIONS = ['一世', '二世', '三世', '四世', '五世', '六世', '七世', '八世', '九世', '十世', '十一世', '十二世'];
const NAMES = ['张守仁', '张承业', '张文远', '张景明', '张汝舟', '张茂才', '李延龄', '李伯安', '李道济', '王宗岳', '王砚田', '陈敬之', '陈河清', '刘崇文', '刘世显'];

function headerRow(order: string[]): SpecRow {
  const labels: Record<string, string> = {
    generation: '世代',
    name: '姓名',
    branch: '支系',
    note: '考订',
  };
  return {
    section: 'thead',
    label: 'header-group',
    cells: order.map((role) => ({ tag: 'th' as const, role: role as SpecCell['role'], segments: [text(labels[role] ?? role)] })),
  };
}

function regularSpec(prefix: string, index: number, rng: () => number): GenealogySpec {
  const id = `R-${prefix}${String(index + 1).padStart(4, '0')}`;
  const lineageId = `LIN-REG-${prefix}${String(index + 1).padStart(4, '0')}`;
  const branch = BRANCHES[Math.floor(rng() * BRANCHES.length)];
  const pattern = index % 12;
  const order = pattern % 7 === 0
    ? ['name', 'generation', 'note', 'branch']
    : ['generation', 'name', 'branch', 'note'];
  const form: FragmentForm = pattern === 3 ? 'single-cell' : pattern === 5 ? 'empty-row' : pattern === 7 ? 'header-group' : pattern === 11 ? 'footnote' : 'full-table';
  const columnOrder = order;

  if (form === 'single-cell') {
    return {
      id, lineageId, ancestorBranch: branch, form, columnOrder,
      standalone: 'cell',
      categories: ['单单元格', '列顺序声明'],
      rows: [{ section: 'tbody', cells: [{ tag: 'td', role: 'name', segments: [link(NAMES[index % NAMES.length], `/genealogy/${lineageId}/person/${index + 1}`)] }] }],
    };
  }
  if (form === 'empty-row') {
    return {
      id, lineageId, ancestorBranch: branch, form,
      standalone: 'row',
      categories: ['空行'],
      rows: [{ section: 'tbody', label: 'empty-row', className: 'empty-row', cells: [{ tag: 'td', role: 'cell', colspan: order.length, className: 'empty-cell', segments: [] }] }],
    };
  }

  const rows: SpecRow[] = [headerRow(order)];
  const rowCount = 2 + Math.floor(rng() * 3);
  for (let rowIndex = 0; rowIndex < rowCount; rowIndex += 1) {
    const generation = GENERATIONS[(index + rowIndex) % GENERATIONS.length];
    const name = NAMES[(index + rowIndex * 3) % NAMES.length];
    const cells: SpecCell[] = [];
    const useRowspan = pattern === 1 && rowIndex === 0;
    if (order[0] === 'generation') {
      cells.push({
        role: 'generation',
        rowspan: useRowspan ? 2 : 1,
        segments: [text(generation)],
      });
    }
    cells.push({
      role: 'name',
      segments: [link(name, `/genealogy/${lineageId}/person/${index * 7 + rowIndex + 1}`)],
    });
    if (order.includes('branch')) cells.push({ role: 'branch', segments: [text(branch.split('·').slice(-1)[0])] });
    cells.push({
      role: 'note',
      segments: [text(rowIndex === 0 ? '据谱校录，行款清晰。' : '与墓志互证，暂存异文。')],
    });
    if (order[0] !== 'generation') cells.unshift({ role: 'generation', segments: [text(generation)] });
    rows.push({ section: 'tbody', label: 'lineage-row', cells });
    if (useRowspan) {
      const nextName = NAMES[(index + (rowIndex + 1) * 3) % NAMES.length];
      rows.push({
        section: 'tbody',
        label: 'lineage-row',
        cells: [
          { role: 'name', segments: [link(nextName, `/genealogy/${lineageId}/person/${index * 7 + rowIndex + 2}`)] },
          { role: 'branch', segments: [text(branch.split('·').slice(-1)[0])] },
          { role: 'note', segments: [text('同世代并列，合并单元格归属本世代行段。')] },
        ],
      });
      rowIndex += 1;
    }
  }

  if (form === 'header-group' || pattern === 7) {
    rows.unshift({
      section: 'thead',
      label: 'header-group',
      cells: [{ tag: 'th', role: 'header', colspan: order.length, segments: [text(`${branch}世系表`)] }],
    });
  }
  if (form === 'footnote' || pattern === 11) {
    rows.push({
      section: 'tfoot',
      label: 'footnote-separator',
      className: 'footnote-separator',
      cells: [{ role: 'separator', colspan: order.length, segments: [hr()] }],
    });
    rows.push({
      section: 'tfoot',
      label: 'footnote',
      className: 'footnote-row',
      commentsBefore: [`脚注区块 ${id}：注释包裹内容不得落入最后单元`],
      cells: [{
        role: 'footnote',
        colspan: order.length,
        segments: [text('注：此条与族谱卷次、碑阴题名互校；'), link('查看谱系来源', `/genealogy/${lineageId}/source/${index + 1}`), text('。')],
      }],
    });
  }

  return {
    id, lineageId, ancestorBranch: branch, form, columnOrder: order,
    categories: [
      ...(pattern === 1 ? ['跨行合并'] : []),
      ...(form === 'header-group' ? ['表头分组'] : []),
      ...(form === 'footnote' ? ['脚注分隔', '注释包裹'] : []),
      '列顺序声明',
    ],
    commentsAfter: form === 'footnote' ? [`脚注区块结束 ${id}`] : [],
    rows,
  };
}

function duplicateClone(source: GenealogySpec, cloneId: string, prefix: string, cloneIndex: number): GenealogySpec {
  return {
    ...source,
    id: cloneId,
    form: 'duplicate',
    categories: [...source.categories, '重复世系'],
    duplicateGroup: `DUP-${source.lineageId}`,
    representativeOf: source.id,
    commentsAfter: [...(source.commentsAfter ?? []), `重复提交副本 ${prefix}${cloneIndex}`],
  };
}

function curatedSpecs(prefix: string): GenealogySpec[] {
  const specs: GenealogySpec[] = [];
  specs.push({
    id: `G-${prefix}001`, lineageId: 'LIN-ZHANG-QH-01', ancestorBranch: '清河张氏·北支·长房', form: 'full-table',
    columnOrder: ['generation', 'name', 'branch', 'note'], categories: ['跨行合并', '列顺序声明'],
    rows: [
      headerRow(['generation', 'name', 'branch', 'note']),
      { section: 'tbody', label: 'generation-row', cells: [
        { role: 'generation', rowspan: 2, segments: [text('三世')] },
        { role: 'name', segments: [link('张守仁', '/genealogy/LIN-ZHANG-QH-01/person/zhang-shouren')] },
        { role: 'branch', segments: [text('北支长房')] },
        { role: 'note', segments: [text('明初自清河迁济南')] },
      ] },
      { section: 'tbody', label: 'lineage-row', cells: [
        { role: 'name', segments: [link('张承业', '/genealogy/LIN-ZHANG-QH-01/person/zhang-chengye')] },
        { role: 'branch', segments: [text('北支长房')] },
        { role: 'note', segments: [text('守仁次子，承三世行段')] },
      ] },
    ],
  });
  specs.push({
    id: `G-${prefix}002`, lineageId: 'LIN-LI-LONGXI-02', ancestorBranch: '陇西李氏·西支·三房', form: 'header-group',
    columnOrder: ['generation', 'name', 'branch', 'note'], categories: ['表头分组', '跨列合并'],
    rows: [
      { section: 'thead', label: 'header-group', cells: [{ tag: 'th', role: 'header', colspan: 4, segments: [text('陇西李氏西支世系表（同治抄本）')] }] },
      headerRow(['generation', 'name', 'branch', 'note']),
      { section: 'tbody', cells: [
        { role: 'generation', segments: [text('五世')] }, { role: 'name', segments: [link('李延龄', '/genealogy/LIN-LI-LONGXI-02/person/li-yanling')] },
        { role: 'branch', segments: [text('西支三房')] }, { role: 'note', segments: [text('族长签注')] },
      ] },
      { section: 'tbody', cells: [
        { role: 'generation', segments: [text('六世')] }, { role: 'name', segments: [link('李伯安', '/genealogy/LIN-LI-LONGXI-02/person/li-boan')] },
        { role: 'branch', segments: [text('西支三房')] }, { role: 'note', segments: [text('外出经商，谱存其名')] },
      ] },
    ],
  });
  const dupSource: GenealogySpec = {
    id: `G-${prefix}005`, lineageId: 'LIN-DUP-HE-09', ancestorBranch: '河间何氏·北支', form: 'duplicate',
    columnOrder: ['generation', 'name', 'branch'], categories: ['重复世系', '列顺序声明'], duplicateGroup: 'DUP-LIN-DUP-HE-09',
    rows: [
      headerRow(['generation', 'name', 'branch']),
      { section: 'tbody', cells: [
        { role: 'generation', segments: [text('七世')] }, { role: 'name', segments: [link('何观澜', '/genealogy/LIN-DUP-HE-09/person/he-guanlan')] },
        { role: 'branch', segments: [text('北支')] },
      ] },
      { section: 'tbody', cells: [
        { role: 'generation', segments: [text('八世')] }, { role: 'name', segments: [link('何清源', '/genealogy/LIN-DUP-HE-09/person/he-qingyuan')] },
        { role: 'branch', segments: [text('北支')] },
      ] },
    ],
  };
  specs.push(dupSource);
  specs.push(duplicateClone(dupSource, `G-${prefix}006`, prefix, 1));
  specs.push({
    id: `G-${prefix}008`, lineageId: 'LIN-SINGLE-ZHAO-11', ancestorBranch: '赵郡赵氏·东支', form: 'single-cell',
    categories: ['单单元格'], standalone: 'cell',
    rows: [{ section: 'tbody', cells: [{ tag: 'td', role: 'name', segments: [link('赵观澜', '/genealogy/LIN-SINGLE-ZHAO-11/person/zhao-guanlan')] }] }],
  });
  specs.push({
    id: `G-${prefix}009`, lineageId: 'LIN-EMPTY-QIAN-12', ancestorBranch: '钱塘钱氏·南支', form: 'empty-row',
    categories: ['空行'], standalone: 'row',
    rows: [{ section: 'tbody', label: 'empty-row', className: 'empty-row', cells: [{ tag: 'td', colspan: 4, className: 'empty-cell', segments: [] }] }],
  });
  specs.push({
    id: `G-${prefix}010`, lineageId: 'LIN-BLANK-COMMENT-13', ancestorBranch: '空白批·无支系', form: 'empty-row',
    categories: ['空行', '注释包裹'], commentsBefore: ['空行片段：仅有提交注释，没有可见文字'], rows: [],
  });
  specs.push({
    id: `G-${prefix}004`, lineageId: 'LIN-CHEN-YINGCHUAN-04', ancestorBranch: '颍川陈氏·南支·二房', form: 'full-table',
    columnOrder: ['name', 'generation', 'note', 'branch'], categories: ['列顺序声明'],
    tableAttrs: { 'data-column-source': 'vol4-declaration' },
    rows: [
      { section: 'thead', cells: [
        { tag: 'th', role: 'name', segments: [text('姓名')] },
        { tag: 'th', role: 'generation', segments: [text('世代')] },
        { tag: 'th', role: 'note', segments: [text('考订')] },
        { tag: 'th', role: 'branch', segments: [text('支系')] },
      ] },
      { section: 'tbody', cells: [
        { role: 'name', attrs: { 'data-role': 'name' }, segments: [link('陈敬之', '/genealogy/LIN-CHEN-YINGCHUAN-04/person/chen-jingzhi')] },
        { role: 'generation', attrs: { 'data-role': 'generation' }, segments: [text('九世')] },
        { role: 'note', attrs: { 'data-role': 'note' }, segments: [text('列顺序按志愿者声明')] },
        { role: 'branch', attrs: { 'data-role': 'branch' }, segments: [text('南支二房')] },
      ] },
    ],
  });
  specs.push({
    id: `G-${prefix}003`, lineageId: 'LIN-WANG-TAIYUAN-03', ancestorBranch: '太原王氏·东支·长房', form: 'footnote',
    columnOrder: ['generation', 'name', 'branch', 'note'], categories: ['脚注分隔', '注释包裹'],
    commentsBefore: ['脚注区块开始 FN-G003：注释包裹的脚注须归本表格最后单元'],
    commentsAfter: ['脚注区块结束 FN-G003'],
    rows: [
      headerRow(['generation', 'name', 'branch', 'note']),
      { section: 'tbody', cells: [
        { role: 'generation', segments: [text('十二世')] }, { role: 'name', segments: [link('王砚田', '/genealogy/LIN-WANG-TAIYUAN-03/person/wang-yantian')] },
        { role: 'branch', segments: [text('东支长房')] }, { role: 'note', segments: [text('谱图与碑刻一致')] },
      ] },
      { section: 'tfoot', label: 'footnote-separator', className: 'footnote-separator', cells: [{ role: 'separator', colspan: 4, segments: [hr()] }] },
      { section: 'tfoot', label: 'footnote', className: 'footnote-row', commentsBefore: ['FN-G003 注释行'], cells: [{
        role: 'footnote', colspan: 4,
        segments: [text('注：据光绪《太原王氏族谱》卷二校录；'), link('族谱影像', '/genealogy/LIN-WANG-TAIYUAN-03/source/vol2'), text('脚注归属本 tfoot 单元。')],
      }] },
    ],
  });
  return specs;
}

function mutationSpecs(prefix: string): GenealogySpec[] {
  const payloads: Array<{ category: string; code: string; path: string; keyword: string; html: (id: string) => string }> = [
    { category: 'unsafe-structure', code: 'DISALLOWED_STRUCTURE_TAG', path: 'html/script', keyword: '<script>', html: () => '<script>alert("genealogy-xss")</script>' },
    { category: 'unsafe-structure', code: 'DISALLOWED_STRUCTURE_TAG', path: 'html/img', keyword: 'onerror', html: () => '<img src="/missing.png" alt="谱系图" onerror="fetch(\'/collect\')">' },
    { category: 'unsafe-structure', code: 'DISALLOWED_STRUCTURE_TAG', path: 'html/iframe', keyword: '<iframe', html: () => '<iframe src="https://example.invalid/embed" width="1" height="1"></iframe>' },
    { category: 'unsafe-structure', code: 'DISALLOWED_STRUCTURE_TAG', path: 'html/svg', keyword: '<svg', html: () => '<svg onload="alert(1)"><circle r="1"/></svg>' },
    { category: 'unsafe-structure', code: 'DISALLOWED_STRUCTURE_TAG', path: 'html/object', keyword: '<object', html: () => '<object data="/x.swf"></object>' },
    { category: 'unsafe-structure', code: 'DISALLOWED_STRUCTURE_TAG', path: 'html/form', keyword: '<form', html: () => '<form action="/collect"><input name="lineage" value="LIN-X"></form>' },
    { category: 'attribute-boundary', code: 'EVENT_HANDLER_ATTRIBUTE', path: 'html/td/@onmouseover', keyword: 'onmouseover', html: () => '<td data-role="note" onmouseover="alert(1)">正常考订文字</td>' },
    { category: 'attribute-boundary', code: 'EVENT_HANDLER_ATTRIBUTE', path: 'html/a/@onclick', keyword: 'onclick', html: () => '<a href="https://gazette.local/genealogy/LIN-MUT/person/1" onclick="alert(1)">正常姓名链接</a>' },
    { category: 'attribute-boundary', code: 'STYLE_ATTRIBUTE_FORBIDDEN', path: 'html/td/@style', keyword: 'style=', html: () => '<td style="position:absolute;left:-9999px">隐藏的伪造支系</td>' },
    { category: 'dangerous-link', code: 'UNSAFE_LINK_TARGET', path: 'html/a/@href', keyword: 'javascript:', html: () => '<a href="javascript:alert(document.cookie)">伪谱链接</a>' },
    { category: 'dangerous-link', code: 'UNSAFE_LINK_TARGET', path: 'html/a/@href', keyword: '&#106;avascript', html: () => '<a href="&#106;avascript:alert(1)">实体变形链接</a>' },
    { category: 'dangerous-link', code: 'UNSAFE_LINK_TARGET', path: 'html/a/@href', keyword: 'data:text/html', html: () => '<a href="data:text/html,<script>alert(1)</script>">数据协议</a>' },
    { category: 'nested-structure', code: 'NESTED_TABLE_STRUCTURE', path: 'html/table[nested]', keyword: '<table', html: () => '<table><tbody><tr><td>伪造世代</td><td>伪造姓名</td></tr></tbody></table>' },
    { category: 'nested-structure', code: 'EXCESSIVE_NESTING_DEPTH', path: 'html/root/depth', keyword: '<span', html: (id) => `<span>${'<span>'.repeat(18)}${id} 深层嵌套${'</span>'.repeat(18)}</span>` },
    { category: 'attribute-boundary', code: 'UNTERMINATED_ATTRIBUTE_VALUE', path: 'html/td/@data-boundary', keyword: 'data-boundary="', html: () => '<td data-boundary="broken><script>alert(1)</script></td>' },
    { category: 'attribute-boundary', code: 'COMMENT_CONTAINS_MARKUP_BOUNDARY', path: 'html/comment', keyword: '<!--', html: () => '<!-- <table><tr><td>注释中夹带结构</td></tr></table> --><span>注释外文字</span>' },
  ];

  const specs: GenealogySpec[] = [];
  let mutationIndex = 0;
  for (let round = 0; round < 2; round += 1) {
    for (const payload of payloads) {
      mutationIndex += 1;
      const id = `X-${prefix}${String(mutationIndex).padStart(3, '0')}`;
      const lineageId = `LIN-MUT-${prefix}${String(mutationIndex).padStart(3, '0')}`;
      const malicious = payload.html(id);
      const customCell = payload.path.includes('/td/') || payload.path.includes('/a/') ? malicious : `<td data-role="note">${malicious}</td>`;
      const html = `<table data-column-order="generation,name,branch,note"><thead><tr><th data-role="generation">世代</th><th data-role="name">姓名</th><th data-role="branch">支系</th><th data-role="note">考订</th></tr></thead><tbody><tr><td data-role="generation">五世</td><td data-role="name">变异样本${mutationIndex}</td><td data-role="branch">候选支系</td>${customCell}</tr></tbody></table>`;
      specs.push({
        id, lineageId, ancestorBranch: '变异候选·待裁定支系', form: 'mutation',
        categories: [payload.category, payload.code], rawHtml: html, expectedVerdict: 'reject',
        plantedIssues: [{ category: payload.category, code: payload.code, path: payload.path, keyword: payload.keyword }],
      });
    }
  }
  return specs.slice(0, 32);
}

export function buildCorpus(scale: 1 | 3, seed = 20261211): GeneratedCorpus {
  const shardCount = scale;
  const allSpecs: GenealogySpec[] = [];
  for (let shard = 0; shard < shardCount; shard += 1) {
    const prefix = scale === 1 ? '' : `S${shard + 1}-`;
    const rng = mulberry32(seed + shard * 1009);
    const curated = curatedSpecs(prefix);
    const mutations = mutationSpecs(prefix);
    const curatedLegalCount = curated.length;
    const mutationCount = mutations.length;
    const regularCount = 400 - curatedLegalCount - mutationCount;
    const regularUniqueCount = regularCount - 12;
    const regular: GenealogySpec[] = [];
    for (let index = 0; index < regularUniqueCount; index += 1) {
      regular.push(regularSpec(prefix, index, rng));
    }
    const duplicateSourceIndexes = [5, 29, 61, 97, 131, 173, 211, 249, 283, 311, 331, Math.max(0, regularUniqueCount - 2)];
    duplicateSourceIndexes.forEach((sourceIndex, duplicateIndex) => {
      const source = regular[sourceIndex];
      const cloneId = `R-${prefix}D${String(duplicateIndex + 1).padStart(3, '0')}`;
      regular.push(duplicateClone(source, cloneId, prefix, duplicateIndex + 1));
    });
    if (scale === 3) {
      for (const spec of [...curated, ...regular, ...mutations]) {
        spec.lineageId = `${spec.lineageId}-SH${shard + 1}`;
        if (spec.duplicateGroup) spec.duplicateGroup = `${spec.duplicateGroup}-SH${shard + 1}`;
      }
    }
    allSpecs.push(...curated, ...regular, ...mutations);
  }

  const batchId = scale === 1 ? 'genealogy-batch-400' : 'genealogy-batch-1200';
  const generatedAt = new Date('2026-12-11T01:00:00.000Z').toISOString();
  const batch: FragmentBatch = {
    schema: 'genealogy-fragment-batch-v1',
    batchId,
    seed,
    scale,
    generatedAt,
    fragments: allSpecs.map((spec) => ({
      id: spec.id,
      lineageId: spec.lineageId,
      ancestorBranch: spec.ancestorBranch,
      form: spec.form,
      html: spec.rawHtml ?? renderSpec(spec).html,
      sourceBatch: batchId,
    })),
  };

  const reference = {
    schema: 'genealogy-structure-reference-v1' as const,
    batchId,
    seed,
    scale,
    generatedAt,
    fragments: allSpecs.map((spec) => renderSpec(spec).reference),
  };

  const duplicateGroups = new Map<string, string[]>();
  for (const spec of allSpecs) {
    if (spec.duplicateGroup) {
      const list = duplicateGroups.get(spec.duplicateGroup) ?? [];
      list.push(spec.id);
      duplicateGroups.set(spec.duplicateGroup, list);
    }
  }
  const manifest: CorpusManifest = {
    schema: 'genealogy-corpus-manifest-v1',
    batchId,
    seed,
    scale,
    totals: {
      total: allSpecs.length,
      legal: allSpecs.filter((spec) => (spec.expectedVerdict ?? 'accept') === 'accept').length,
      mutation: allSpecs.filter((spec) => spec.form === 'mutation').length,
      duplicateGroups: duplicateGroups.size,
    },
    fragments: allSpecs.map((spec) => ({
      id: spec.id,
      lineageId: spec.lineageId,
      ancestorBranch: spec.ancestorBranch,
      form: spec.form,
      expectedVerdict: spec.expectedVerdict ?? 'accept',
      categories: spec.categories,
      plantedIssues: spec.plantedIssues,
      duplicateGroup: spec.duplicateGroup,
      representativeOf: spec.representativeOf,
    })),
  };
  return { batch, reference, manifest };
}
