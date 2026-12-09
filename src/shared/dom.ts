export type Child = Node | string | null | undefined | false;

interface ElOptions {
  className?: string;
  text?: string;
  attrs?: Record<string, string>;
  dataset?: Record<string, string>;
  aria?: Record<string, string>;
  on?: Record<string, EventListener>;
}

export function el<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  options: ElOptions = {},
  ...children: Child[]
): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag);
  if (options.className) node.className = options.className;
  if (options.text !== undefined) node.textContent = options.text;
  if (options.attrs) {
    for (const [name, value] of Object.entries(options.attrs)) node.setAttribute(name, value);
  }
  if (options.dataset) {
    for (const [key, value] of Object.entries(options.dataset)) node.dataset[key] = value;
  }
  if (options.aria) {
    for (const [name, value] of Object.entries(options.aria)) node.setAttribute(`aria-${name}`, value);
  }
  if (options.on) {
    for (const [event, listener] of Object.entries(options.on)) node.addEventListener(event, listener);
  }
  for (const child of children) {
    if (child === null || child === undefined || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(child));
  }
  return node;
}

export function clearNode(node: Node): void {
  while (node.firstChild) node.removeChild(node.firstChild);
}

export function showToast(message: string): void {
  const toast = document.getElementById('toast');
  if (!toast) return;
  toast.textContent = message;
  toast.classList.add('show');
  window.setTimeout(() => toast.classList.remove('show'), 1600);
}

export function openModal(content: HTMLElement): () => void {
  const root = document.getElementById('modal-root');
  if (!root) return () => undefined;
  const backdrop = el('div', { className: 'modal-backdrop', attrs: { role: 'presentation' } }, content);
  content.setAttribute('role', 'dialog');
  content.setAttribute('aria-modal', 'true');
  root.append(backdrop);
  const previousFocus = document.activeElement as HTMLElement | null;
  const closeButton = content.querySelector<HTMLButtonElement>('[data-modal-close]');
  closeButton?.focus();

  const close = () => {
    backdrop.remove();
    document.removeEventListener('keydown', onKey);
    previousFocus?.focus?.();
  };
  const onKey = (event: KeyboardEvent) => {
    if (event.key === 'Escape') close();
  };
  backdrop.addEventListener('click', (event) => {
    if (event.target === backdrop) close();
  });
  document.addEventListener('keydown', onKey);
  return close;
}

export function detailRow(label: string, value: string, field?: string): DocumentFragment {
  const dt = el('dt', { text: label });
  const dd = el('dd', { text: value });
  if (field) dd.dataset.field = field;
  const fragment = document.createDocumentFragment();
  fragment.append(dt, dd);
  return fragment;
}
