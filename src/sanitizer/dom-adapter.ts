export interface DomDocument {
  parse(html: string): DomNode;
  serialize(node: DomNode): string;
}

export type DomNode = {
  nodeType: number;
  nodeName: string;
  textContent: string;
  attributes?: Array<{ name: string; value: string }>;
  parentNode: DomNode | null;
  childNodes: DomNode[];
  removeChild?(child: DomNode): void;
  setAttribute?(name: string, value: string): void;
  removeAttribute?(name: string): void;
  insertBefore?(newNode: DomNode, ref: DomNode | null): void;
};

export const ELEMENT_NODE = 1;
export const TEXT_NODE = 3;
export const COMMENT_NODE = 8;
export const DOCUMENT_NODE = 9;
export const DOCUMENT_FRAGMENT_NODE = 11;
export const PROCESSING_INSTRUCTION_NODE = 7;

export function browserDocument(): DomDocument {
  return {
    parse(html: string): DomNode {
      const doc = new DOMParser().parseFromString(`<div id="__root__">${html}</div>`, 'text/html');
      const root = doc.getElementById('__root__')!;
      return root as unknown as DomNode;
    },
    serialize(node: DomNode): string {
      return (node as unknown as HTMLElement).innerHTML;
    },
  };
}
