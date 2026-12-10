import type {
  AttributionItem,
  AttributionRole,
  FragmentInput,
  FragmentReference,
  ParsedCell,
  ParsedRow,
  ParsedTable,
  ParseResult,
  ReferenceCell,
  ReferenceRow,
} from './types.js';
import { domPath, escapeHtml, getAttr, isBlankText } from './text-utils.js';
import { nodeText } from './html-parser.js';

const ROLE_BY_HEADER: Array<[RegExp, AttributionRole]> = [
  [/世代|世系|代次|辈分/, 'generation'],
  [/姓名|名讳|名字|人物/, 'name'],
  [/支系|分支|房支|宗族|氏族/, 'branch'],
  [/备注|考订|校注|注释|说明|行第/, 'note'],
];

const DECLARED_ROLES: AttributionRole[] = [
  'generation', 'name', 'branch', 'note', 'header', 'cell',
];

function positiveInt(value: string | undefined, fallback: number): number {
  if (value === undefined) return fallback;
  const parsed = Number.parseInt(value, 10);
  return Number.isFinite(parsed) && parsed >= 1 ? parsed : fallback;
}

function roleFromText(text: string): AttributionRole | undefined {
  const compact = text.replace(/\s+/g, '');
  for (const [pattern, role] of ROLE_BY_HEADER) {
    if (pattern.test(compact)) return role;
  }
  return undefined;
}

function parseColumnOrder(table: { attrs: Map<string, string> }): AttributionRole[] | undefined {
  const raw = table.attrs.get('data-column-order') ?? table.attrs.get('data-col-order');
  if (!raw) return undefined;
  const roles = raw.split(/[,|;，；]/).map((part) => part.trim().toLowerCase()).filter(Boolean);
  const mapped = roles.map((role) => (DECLARED_ROLES.includes(role as AttributionRole) ? role as AttributionRole : undefined));
  return mapped.every(Boolean) ? mapped as AttributionRole[] : undefined;
}

interface RawRowSource {
  element: import('./types.js').ElementNode;
  section: 'thead' | 'tbody' | 'tfoot';
}

function rowSources(parse: ParseResult): { table: import('./types.js').ElementNode; sources: RawRowSource[]; syntheticWrapper: boolean } {
  const outerTable = parse.tables[0];
  if (outerTable) {
    const sources: RawRowSource[] = [];
    for (const child of outerTable.children) {
      if (child.type !== 'element') continue;
      const tag = child.tag.toLowerCase();
      if (tag === 'thead' || tag === 'tbody' || tag === 'tfoot') {
        for (const rowChild of child.children) {
          if (rowChild.type === 'element' && rowChild.tag.toLowerCase() === 'tr') {
            sources.push({ element: rowChild, section: tag });
          }
        }
      } else if (tag === 'tr') {
        sources.push({ element: child, section: 'tbody' });
      }
    }
    return { table: outerTable, sources, syntheticWrapper: false };
  }

  const sources: RawRowSource[] = [];
  for (const child of parse.root.children) {
    if (child.type === 'element' && child.tag.toLowerCase() === 'tr') {
      sources.push({ element: child, section: 'tbody' });
    }
  }
  const syntheticTable = {
    type: 'element' as const,
    tag: 'table',
    attrs: new Map<string, string>(),
    attrRanges: new Map(),
    range: parse.root.range,
    children: [],
  };
  return { table: syntheticTable, sources, syntheticWrapper: true };
}

function buildRows(parse: ParseResult): ParsedRow[] {
  const { table, sources, syntheticWrapper } = rowSources(parse);
  const rows: ParsedRow[] = [];
  sources.forEach((source, rowIndex) => {
    const rowElement = source.element;
    const cellElements = rowElement.children.filter(
      (child): child is import('./types.js').ElementNode =>
        child.type === 'element' && (child.tag.toLowerCase() === 'td' || child.tag.toLowerCase() === 'th'),
    );
    const cells: ParsedCell[] = cellElements.map((cellElement, cellOrdinal) => {
      const tag = cellElement.tag.toLowerCase() === 'th' ? 'th' : 'td';
      return {
        tag,
        attrs: cellElement.attrs,
        attrRanges: cellElement.attrRanges,
        range: cellElement.range,
        children: cellElement.children,
        cellOrdinal: cellOrdinal + 1,
        rowIndex,
        section: source.section,
        rowSegment: `${source.section}:row-${String(rowIndex + 1).padStart(2, '0')}`,
        domPath: domPath(cellElement, table),
        gridRow: rowIndex,
        gridCol: 0,
        rowspan: positiveInt(cellElement.attrs.get('rowspan'), 1),
        colspan: positiveInt(cellElement.attrs.get('colspan'), 1),
        role: tag === 'th' ? 'header' : 'cell',
        text: nodeText(cellElement),
      };
    });
    rows.push({
      section: source.section,
      rowIndex,
      rowSegment: `${source.section}:row-${String(rowIndex + 1).padStart(2, '0')}`,
      rowLabel: rowElement.attrs.get('data-row-label') ?? undefined,
      domPath: domPath(rowElement, table),
      cells,
      range: rowElement.range,
    });
  });

  const activeSpans: number[] = [];
  for (const row of rows) {
    let column = 0;
    for (const cell of row.cells) {
      while (activeSpans[column] && activeSpans[column] > 0) column += 1;
      cell.gridRow = row.rowIndex;
      cell.gridCol = column;
      for (let offset = 0; offset < cell.colspan; offset += 1) {
        const gridColumn = column + offset;
        activeSpans[gridColumn] = cell.rowspan;
      }
      column += cell.colspan;
    }
    for (let columnIndex = 0; columnIndex < activeSpans.length; columnIndex += 1) {
      if (activeSpans[columnIndex] > 0) activeSpans[columnIndex] -= 1;
    }
  }

  const columnOrder = parse.tables[0] ? parseColumnOrder(parse.tables[0]) : undefined;
  const headerRoleByColumn = new Map<number, AttributionRole>();
  for (const row of rows) {
    if (row.section !== 'thead' && !row.cells.some((cell) => cell.tag === 'th')) continue;
    for (const cell of row.cells) {
      const inferred = roleFromText(cell.text);
      if (inferred && !headerRoleByColumn.has(cell.gridCol)) headerRoleByColumn.set(cell.gridCol, inferred);
    }
  }

  for (const row of rows) {
    const rowClass = row.cells.map((cell) => cell.attrs.get('class') ?? '').join(' ');
    const rowText = row.cells.map((cell) => cell.text).join(' ').replace(/\s+/g, '').trim();
    const hasOnlyHr = row.cells.length === 1 && row.cells[0].children.some(
      (node) => node.type === 'element' && node.tag.toLowerCase() === 'hr',
    ) && rowText.length === 0;

    if (/footnote-separator|separator-row|脚注分隔/.test(rowClass) || hasOnlyHr) {
      row.rowLabel ??= 'footnote-separator';
      for (const cell of row.cells) cell.role = 'separator';
    } else if (/footnote-row|footnote|注释行|脚注/.test(rowClass) || /^(注|脚注|注释)[：:]/.test(rowText)) {
      row.rowLabel ??= 'footnote';
      for (const cell of row.cells) cell.role = 'footnote';
    } else if (row.cells.every((cell) => isBlankText(cell.text) && !cell.children.some((node) => node.type === 'element' && node.tag === 'br'))) {
      row.rowLabel ??= 'empty-row';
    } else if (row.section === 'thead') {
      row.rowLabel ??= rows.filter((candidate) => candidate.section === 'thead').length > 1 ? 'header-group-row' : 'header-group';
    } else {
      row.rowLabel ??= 'lineage-row';
    }

    for (const cell of row.cells) {
      const explicitRole = cell.attrs.get('data-role')?.toLowerCase();
      if (explicitRole && DECLARED_ROLES.includes(explicitRole as AttributionRole)) {
        cell.role = explicitRole as AttributionRole;
        continue;
      }
      if (cell.role === 'separator' || cell.role === 'footnote') continue;
      if (cell.tag === 'th') {
        cell.role = roleFromText(cell.text) ?? 'header';
        continue;
      }
      if (columnOrder && cell.gridCol < columnOrder.length) {
        cell.role = columnOrder[cell.gridCol];
        continue;
      }
      const headerRole = headerRoleByColumn.get(cell.gridCol);
      if (headerRole) cell.role = headerRole;
    }
  }

  if (syntheticWrapper) {
    for (const row of rows) {
      row.domPath = row.domPath.replace(/^#document>/, 'table>tbody>');
      for (const cell of row.cells) {
        cell.domPath = cell.domPath.replace(/^#document>/, 'table>tbody>');
      }
    }
  }

  return rows;
}

function collectItems(rows: ParsedRow[], fragmentId: string): { items: AttributionItem[]; links: AttributionItem[] } {
  const items: AttributionItem[] = [];
  const links: AttributionItem[] = [];
  let ordinal = 0;

  const addItem = (
    kind: 'text' | 'link',
    text: string,
    cell: ParsedCell,
    href?: string,
  ): AttributionItem => {
    ordinal += 1;
    const item: AttributionItem = {
      ordinal,
      kind,
      text,
      href,
      rowIndex: cell.rowIndex,
      rowSegment: cell.rowSegment,
      rowLabel: rows[cell.rowIndex]?.rowLabel,
      cellOrdinal: cell.cellOrdinal,
      cellPath: cell.domPath,
      gridRow: cell.gridRow,
      gridCol: cell.gridCol,
      rowspan: cell.rowspan,
      colspan: cell.colspan,
      role: cell.role,
      ownerKey: `${fragmentId}:${cell.rowSegment}:cell-${cell.cellOrdinal}:grid-${cell.gridRow}-${cell.gridCol}`,
    };
    items.push(item);
    if (kind === 'link') links.push(item);
    return item;
  };

  const walk = (node: import('./types.js').ParseNode, cell: ParsedCell): void => {
    if (node.type === 'text') {
      if (!isBlankText(node.value)) addItem('text', node.value, cell);
      return;
    }
    if (node.type === 'comment') return;
    if (node.tag.toLowerCase() === 'a') {
      const href = node.attrs.get('href');
      addItem('link', nodeText(node), cell, href);
    }
    for (const child of node.children) walk(child, cell);
  };

  for (const row of rows) {
    for (const cell of row.cells) {
      for (const child of cell.children) walk(child, cell);
    }
  }
  return { items, links };
}

function renderInline(nodes: import('./types.js').ParseNode[]): string {
  const allowedInline = new Set(['a', 'i', 'em', 'b', 'strong', 'cite', 'small', 'span', 'code', 'u', 'br', 'hr']);
  return nodes.map((node) => {
    if (node.type === 'text') return escapeHtml(node.value);
    if (node.type === 'comment') return '';
    const tag = node.tag.toLowerCase();
    if (!allowedInline.has(tag)) return renderInline(node.children);
    if (tag === 'br') return '<br>';
    if (tag === 'hr') return '<hr>';
    const inner = renderInline(node.children);
    if (tag === 'a') {
      const href = node.attrs.get('href') ?? '';
      return `<a href="${escapeHtml(href)}" target="_blank" rel="noopener noreferrer">${inner}</a>`;
    }
    return `<${tag}>${inner}</${tag}>`;
  }).join('');
}

export function renderCanonicalTable(model: ParsedTable, meta: Pick<FragmentInput, 'id' | 'lineageId' | 'ancestorBranch' | 'form'>, columnOrder?: string): string {
  const tableAttrs = [
    'class="gsb-table"',
    `data-fragment-id="${escapeHtml(meta.id)}"`,
    `data-lineage-id="${escapeHtml(meta.lineageId)}"`,
    `data-ancestor-branch="${escapeHtml(meta.ancestorBranch)}"`,
    `data-form="${escapeHtml(meta.form)}"`,
    columnOrder ? `data-column-order="${escapeHtml(columnOrder)}"` : '',
  ].filter(Boolean).join(' ');
  const renderRowHtml = (row: ParsedRow): string => {
    const rowAttrs = [
      'class="gsb-row"',
      `data-row-index="${row.rowIndex}"`,
      `data-row-segment="${escapeHtml(row.rowSegment)}"`,
      row.rowLabel ? `data-row-label="${escapeHtml(row.rowLabel)}"` : '',
    ].filter(Boolean).join(' ');
    const cellsHtml = row.cells.map((cell) => {
      const attrs = [
        `class="gsb-cell gsb-role-${cell.role}"`,
        `data-cell-ordinal="${cell.cellOrdinal}"`,
        `data-cell-path="${escapeHtml(cell.domPath)}"`,
        `data-grid-row="${cell.gridRow}"`,
        `data-grid-col="${cell.gridCol}"`,
        `data-rowspan="${cell.rowspan}"`,
        `data-colspan="${cell.colspan}"`,
        `data-role="${cell.role}"`,
        cell.rowspan > 1 ? `rowspan="${cell.rowspan}"` : '',
        cell.colspan > 1 ? `colspan="${cell.colspan}"` : '',
      ].filter(Boolean).join(' ');
      return `<${cell.tag} ${attrs}>${renderInline(cell.children)}</${cell.tag}>`;
    }).join('');
    return `<tr ${rowAttrs}>${cellsHtml}</tr>`;
  };
  const rowsHtml = (['thead', 'tbody', 'tfoot'] as const).map((section) => {
    const sectionRows = model.rows.filter((row) => row.section === section);
    return sectionRows.length > 0 ? `<${section}>${sectionRows.map(renderRowHtml).join('')}</${section}>` : '';
  }).join('');
  return `<table ${tableAttrs}>${rowsHtml}</table>`;
}

function toReferenceRows(rows: ParsedRow[]): ReferenceRow[] {
  return rows.map((row) => ({
    section: row.section,
    rowIndex: row.rowIndex,
    rowSegment: row.rowSegment,
    rowLabel: row.rowLabel,
    domPath: row.domPath,
    cells: row.cells.map((cell): ReferenceCell => ({
      cellOrdinal: cell.cellOrdinal,
      tag: cell.tag,
      cellPath: cell.domPath,
      gridRow: cell.gridRow,
      gridCol: cell.gridCol,
      rowspan: cell.rowspan,
      colspan: cell.colspan,
      role: cell.role,
      text: cell.text,
      links: cell.children
        .flatMap(function collectLinks(node): Array<{ text: string; href: string }> {
          if (node.type === 'element' && node.tag.toLowerCase() === 'a') {
            return [{ text: nodeText(node), href: node.attrs.get('href') ?? '' }];
          }
          if (node.type === 'element') return node.children.flatMap(collectLinks);
          return [];
        }),
    })),
  }));
}

export function buildTableModel(parse: ParseResult, input: FragmentInput): ParsedTable | undefined {
  const rows = buildRows(parse);
  const { items, links } = collectItems(rows, input.id);
  const columnOrder = parse.tables[0] ? parseColumnOrder(parse.tables[0])?.join(',') : undefined;
  const canonicalHtml = rows.length > 0
    ? renderCanonicalTable({
        root: parse.root,
        table: parse.tables[0] ?? parse.root,
        rows,
        items,
        links,
        textByOwner: new Map(),
        canonicalHtml: '',
        syntheticWrapper: parse.tables.length === 0,
      }, input, columnOrder)
    : '';
  const textByOwner = new Map<string, string[]>();
  for (const item of items.filter((item) => item.kind === 'text')) {
    const list = textByOwner.get(item.ownerKey) ?? [];
    list.push(item.text);
    textByOwner.set(item.ownerKey, list);
  }
  return {
    root: parse.root,
    table: parse.tables[0] ?? parse.root,
    rows,
    items,
    links,
    textByOwner,
    canonicalHtml,
    syntheticWrapper: parse.tables.length === 0,
  };
}

export function buildReferenceFromModel(input: FragmentInput, model: ParsedTable, expectedVerdict: FragmentReference['expectedVerdict'] = 'accept', plantedCategories: string[] = []): FragmentReference {
  const textItems = model.items.filter((item) => item.kind === 'text');
  const visibleTextUnion = [...new Set(textItems.map((item) => item.text))];
  const linkTargets = [...new Set(model.links.map((item) => item.href ?? '').filter(Boolean))];
  return {
    fragmentId: input.id,
    lineageId: input.lineageId,
    ancestorBranch: input.ancestorBranch,
    form: input.form,
    expectedVerdict,
    tablePath: 'table',
    rows: toReferenceRows(model.rows),
    items: model.items,
    visibleTextUnion,
    linkTargets,
    plantedCategories,
  };
}

export function columnOrderFromTable(parse: ParseResult): string | undefined {
  const table = parse.tables[0];
  return table ? getAttr(table, 'data-column-order') ?? getAttr(table, 'data-col-order') : undefined;
}
