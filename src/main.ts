import { snippets } from '../data/snippets';
import { browserDocument } from './sanitizer/dom-adapter';
import { sanitizeSnippet } from './sanitizer/sanitize';
import './styles.css';

declare const __BUILD_ID__: string;

const app = document.getElementById('app')!;
const results = snippets.map((snippet) => ({ snippet, result: sanitizeSnippet(snippet, browserDocument()) }));

const rooms = Array.from(new Set(snippets.map((s) => s.room)));

const render = (filter: string, expanded: Set<string>): void => {
  const keyword = filter.trim().toLowerCase();
  app.replaceChildren();

  const header = document.createElement('header');
  header.innerHTML = '<h1 id="top">档案检索说明与目录</h1><nav class="jumplist"></nav>';
  const jumplist = header.querySelector('.jumplist')!;
  rooms.forEach((room, idx) => {
    const link = document.createElement('a');
    link.href = `#room-${idx}`;
    link.textContent = room;
    link.className = 'jump-link';
    jumplist.append(link);
  });
  app.append(header);

  const search = document.createElement('input');
  search.type = 'search';
  search.placeholder = '检索档案室、题名或正文…';
  search.value = filter;
  search.setAttribute('aria-label', '档案检索');
  search.addEventListener('input', () => render(search.value, expanded));
  app.append(search);

  const main = document.createElement('main');
  let visibleCount = 0;
  rooms.forEach((room, roomIdx) => {
    const groupItems = results.filter(({ snippet, result }) => {
      const haystack = `${snippet.room} ${snippet.label} ${result.retainedText}`.toLowerCase();
      return snippet.room === room && (keyword === '' || haystack.includes(keyword));
    });
    if (groupItems.length === 0) return;
    visibleCount += groupItems.length;

    const section = document.createElement('section');
    section.className = 'room';
    section.id = `room-${roomIdx}`;
    const heading = document.createElement('h2');
    const toggle = document.createElement('button');
    toggle.type = 'button';
    toggle.className = 'toggle';
    const isOpen = expanded.has(room) || keyword !== '';
    toggle.textContent = isOpen ? '收起 ▾' : '展开 ▸';
    toggle.addEventListener('click', () => {
      const next = new Set(expanded);
      if (next.has(room)) next.delete(room);
      else next.add(room);
      render(filter, next);
    });
    heading.append(toggle, document.createTextNode(room));
    section.append(heading);

    const list = document.createElement('div');
    list.className = 'catalog';
    list.hidden = !isOpen;
    groupItems.forEach(({ snippet, result }) => {
      const card = document.createElement('article');
      card.className = `card verdict-${result.verdict}`;
      const meta = document.createElement('p');
      meta.className = 'meta';
      meta.textContent = `${snippet.id} · ${snippet.label} · ${result.verdict === 'admit' ? '准入' : '退回'}`;
      const body = document.createElement('div');
      body.className = 'rich';
      body.innerHTML = result.safeHtml;
      card.append(meta, body);
      if (result.verdict === 'reject') {
        const note = document.createElement('p');
        note.className = 'reason';
        note.textContent = `退回依据：${result.findings.filter((f) => f.severity === 'danger').map((f) => `${f.category}@${f.path}`).join('；')}`;
        card.append(note);
      }
      list.append(card);
    });
    section.append(list);
    main.append(section);
  });

  const summary = document.createElement('p');
  summary.className = 'summary';
  summary.textContent = `构建 ${__BUILD_ID__}｜命中片段 ${visibleCount}/${results.length}`;
  app.append(summary, main);
  performance.mark('archive:first-readable');
};

render('', new Set(rooms));
