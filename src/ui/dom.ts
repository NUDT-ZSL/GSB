export type Child = Node | string | null | undefined | false;

type Props = Record<string, unknown>;

export function h<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  props: Props = {},
  children: Child[] | Child = [],
): HTMLElementTagNameMap[K] {
  const element = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (value === null || value === undefined || value === false) continue;
    if (key === 'class') {
      element.className = String(value);
    } else if (key === 'dataset' && typeof value === 'object') {
      for (const [dataKey, dataValue] of Object.entries(value as Record<string, unknown>)) {
        if (/^[a-zA-Z_$][a-zA-Z0-9_$]*$/.test(dataKey)) {
          (element.dataset as Record<string, string>)[dataKey] = String(dataValue);
        } else {
          element.setAttribute(`data-${dataKey}`, String(dataValue));
        }
      }
    } else if (key === 'value') {
      (element as HTMLInputElement | HTMLTextAreaElement).value = String(value);
    } else if (key === 'checked') {
      (element as HTMLInputElement).checked = Boolean(value);
    } else if (key.startsWith('on') && typeof value === 'function') {
      element.addEventListener(key.slice(2).toLowerCase(), value as EventListener);
    } else if (key === 'html') {
      element.innerHTML = String(value);
    } else {
      element.setAttribute(key, String(value));
    }
  }
  const list = Array.isArray(children) ? children : [children];
  for (const child of list) {
    if (child === null || child === undefined || child === false) continue;
    element.appendChild(typeof child === 'string' ? document.createTextNode(child) : child);
  }
  return element;
}

export function escapeText(value: string): string {
  return value.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
}

let toastTimer: ReturnType<typeof setTimeout> | null = null;
export function showToast(message: string): void {
  let toast = document.querySelector<HTMLDivElement>('[data-testid="toast"]');
  if (!toast) {
    toast = h('div', { class: 'toast', dataset: { testid: 'toast' } });
    document.body.appendChild(toast);
  }
  toast.textContent = message;
  toast.classList.add('show');
  if (toastTimer) clearTimeout(toastTimer);
  toastTimer = setTimeout(() => toast?.classList.remove('show'), 2200);
}

export function yieldToEventLoop(): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, 0));
}
