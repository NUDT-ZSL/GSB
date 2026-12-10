(async () => {
  const params = new URLSearchParams(window.location.search);
  const scale = params.get('batch') === '1200' ? '1200' : '400';
  const status = document.getElementById('lab-status');
  try {
    const response = await fetch(`./generated/lab-state-${scale}.json`, { cache: 'no-store' });
    if (!response.ok) throw new Error(`lab-state-${scale}.json HTTP ${response.status}`);
    const labState = await response.json();
    const root = document.getElementById('probe-root');
    const fragment = document.createDocumentFragment();
    for (const item of labState.fragments) {
      const card = document.createElement('section');
      card.className = 'probe-card';
      card.dataset.probeFragmentId = item.id;
      card.dataset.lineageId = item.lineageId;
      card.dataset.ancestorBranch = item.ancestorBranch;
      card.dataset.form = item.form;
      card.innerHTML = item.html;
      fragment.appendChild(card);
    }
    root.appendChild(fragment);
    window.__extractAttribution = () => {
      const pathForCell = (cell, table) => {
        const parts = [];
        let current = cell;
        while (current) {
          if (current === table) {
            parts.unshift('table');
            break;
          }
          const parent = current.parentElement;
          const tag = current.tagName.toLowerCase();
          if (['thead', 'tbody', 'tfoot', 'colgroup', 'caption'].includes(tag)) {
            parts.unshift(tag);
          } else if (parent) {
            const sameTag = Array.from(parent.children).filter((child) => child.nodeType === 1 && child.tagName === current.tagName);
            const index = sameTag.indexOf(current) + 1;
            parts.unshift(`${tag}:nth-of-type(${index})`);
          } else {
            parts.unshift(tag);
          }
          current = current.parentElement;
        }
        return parts.join('>');
      };
      const cellRecord = (cell) => {
        const row = cell.closest('tr');
        const table = cell.closest('table');
        return {
          rowIndex: row ? row.rowIndex : Number(cell.dataset.gridRow ?? 0),
          rowSegment: row?.dataset.rowSegment ?? '',
          cellOrdinal: Number(cell.dataset.cellOrdinal ?? cell.cellIndex + 1),
          cellPath: pathForCell(cell, table),
          gridRow: Number(cell.dataset.gridRow ?? row?.rowIndex ?? 0),
          gridCol: Number(cell.dataset.gridCol ?? cell.cellIndex),
          role: cell.dataset.role ?? '',
          rowspan: cell.rowSpan,
          colspan: cell.colSpan,
        };
      };
      return Array.from(document.querySelectorAll('.probe-card')).map((card) => {
        const table = card.querySelector('table');
        if (!table) return { fragmentId: card.dataset.probeFragmentId ?? '', textItems: [], links: [] };
        const textItems = [];
        const walker = document.createTreeWalker(table, NodeFilter.SHOW_TEXT);
        let node;
        while ((node = walker.nextNode())) {
          const value = node.nodeValue ?? '';
          if (!value.trim()) continue;
          const cell = node.parentElement?.closest('td,th');
          if (!cell) continue;
          textItems.push({ text: value, ...cellRecord(cell) });
        }
        const links = Array.from(table.querySelectorAll('a[href]')).map((anchor) => {
          const cell = anchor.closest('td,th');
          return { linkText: anchor.textContent ?? '', href: anchor.getAttribute('href') ?? '', text: anchor.textContent ?? '', ...cellRecord(cell) };
        });
        return { fragmentId: card.dataset.probeFragmentId ?? '', textItems, links };
      });
    };
    status.textContent = `ready batch=${scale} fragments=${labState.count}`;
    window.__labReady = true;
    window.__labState = labState;
  } catch (error) {
    status.textContent = `error: ${error.message}`;
    window.__labReady = false;
    window.__labError = String(error);
  }
})();
