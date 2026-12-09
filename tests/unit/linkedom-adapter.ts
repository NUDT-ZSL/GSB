import { parseHTML } from 'linkedom';
import type { DomDocument, DomNode } from '../../src/sanitizer/dom-adapter';

export function linkedomDocument(): DomDocument {
  return {
    parse(html: string): DomNode {
      const { document } = parseHTML(`<div id="__root__">${html}</div>`);
      const root = document.getElementById('__root__')!;
      return root as unknown as DomNode;
    },
    serialize(node: DomNode): string {
      return (node as unknown as HTMLElement).innerHTML;
    },
  };
}
