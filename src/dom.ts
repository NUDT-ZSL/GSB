// 极小的类型安全 DOM 构造助手，替代框架以控制首屏字节与执行时序。

export type Child = Node | string | null | undefined | false;

type Attrs = {
  class?: string;
  text?: string;
  html?: string;
  style?: Partial<CSSStyleDeclaration> | Record<string, string>;
  on?: Record<string, EventListenerOrEventListenerObject>;
  dataset?: Record<string, string | number | boolean | undefined>;
  [key: string]: unknown;
};

const SVG_NS = "http://www.w3.org/2000/svg";

export function h<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  attrs?: Attrs | null,
  ...children: Child[]
): HTMLElementTagNameMap[K] {
  const element = document.createElement(tag);
  applyAttrs(element, attrs);
  appendChildren(element, children);
  return element;
}

export function svg<K extends keyof SVGElementTagNameMap>(
  tag: K,
  attrs?: Record<string, string | number | boolean> | null,
  ...children: Child[]
): SVGElementTagNameMap[K] {
  const element = document.createElementNS(SVG_NS, tag) as SVGElementTagNameMap[K];
  if (attrs) {
    for (const [key, value] of Object.entries(attrs)) {
      if (value == null || value === false) continue;
      element.setAttribute(key, String(value));
    }
  }
  appendChildren(element as unknown as HTMLElement, children);
  return element;
}

function applyAttrs(element: HTMLElement, attrs?: Attrs | null): void {
  if (!attrs) return;
  for (const [key, value] of Object.entries(attrs)) {
    if (value == null || value === false) continue;
    if (key === "class") {
      element.className = String(value);
    } else if (key === "text") {
      element.textContent = String(value);
    } else if (key === "html") {
      element.innerHTML = String(value);
    } else if (key === "style" && typeof value === "object") {
      Object.assign(element.style, value as CSSStyleDeclaration);
    } else if (key === "on" && typeof value === "object") {
      for (const [event, handler] of Object.entries(value as Record<string, EventListener>)) {
        element.addEventListener(event, handler);
      }
    } else if (key === "dataset" && typeof value === "object") {
      for (const [name, dataValue] of Object.entries(value as Record<string, unknown>)) {
        if (dataValue != null) element.dataset[name] = String(dataValue);
      }
    } else if (key.startsWith("data-") || key === "aria-current" || key === "role" || key === "for") {
      element.setAttribute(key, String(value));
    } else if (key in element && key !== "list") {
      try {
        (element as unknown as Record<string, unknown>)[key] = value;
      } catch {
        element.setAttribute(key, String(value));
      }
    } else {
      element.setAttribute(key, String(value));
    }
  }
}

function appendChildren(element: HTMLElement, children: Child[]): void {
  for (const child of children) {
    if (child == null || child === false) continue;
    element.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
}

export function clearElement(element: HTMLElement): void {
  element.replaceChildren();
}

export function closestWindowRow(node: EventTarget | null): HTMLTableRowElement | null {
  if (!(node instanceof Element)) return null;
  return node.closest("tr[data-window-id]") as HTMLTableRowElement | null;
}
