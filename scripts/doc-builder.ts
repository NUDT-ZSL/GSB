import type { LinkRole, RenderNode } from '../src/core/types.js';

export const textNode = (value: string): RenderNode => ({ kind: 'text', value });
export const mathNode = (children: RenderNode[]): RenderNode => ({ kind: 'math', children });
export const boldNode = (children: RenderNode[]): RenderNode => ({ kind: 'strong', children });
export const subNode = (children: RenderNode[]): RenderNode => ({ kind: 'sub', children });
export const supNode = (children: RenderNode[]): RenderNode => ({ kind: 'sup', children });
export const fractionNode = (numerator: RenderNode[], denominator: RenderNode[]): RenderNode => ({
  kind: 'fraction',
  numerator,
  denominator,
});
export const radicalNode = (children: RenderNode[]): RenderNode => ({ kind: 'radical', children });
export const linkNode = (role: LinkRole, href: string, children: RenderNode[]): RenderNode => ({
  kind: 'link',
  role,
  href,
  children,
});
export const imageNode = (src: string, alt: string): RenderNode => ({ kind: 'image', src, alt });

function serializeMath(nodes: RenderNode[]): string {
  return nodes
    .map((node) => {
      switch (node.kind) {
        case 'text':
          return node.value;
        case 'sub':
          return `_{${serializeMath(node.children)}}`;
        case 'sup':
          return `^{${serializeMath(node.children)}}`;
        case 'fraction':
          return `\\frac{${serializeMath(node.numerator)}}{${serializeMath(node.denominator)}}`;
        case 'radical':
          return `\\sqrt{${serializeMath(node.children)}}`;
        case 'math':
          return `$${serializeMath(node.children)}$`;
        case 'strong':
          return `**${serializeInline(node.children)}**`;
        case 'link':
          return `[${serializeInline(node.children)}](${node.href})`;
        case 'image':
          return `![${node.alt}](${node.src})`;
      }
    })
    .join('');
}

export function serializeInline(nodes: RenderNode[]): string {
  return nodes
    .map((node) => {
      switch (node.kind) {
        case 'text':
          return node.value;
        case 'math':
          return node.children.length === 0 ? '$ $' : `$${serializeMath(node.children)}$`;
        case 'strong':
          return `**${serializeInline(node.children)}**`;
        case 'sub':
          return `_{${serializeMath(node.children)}}`;
        case 'sup':
          return `^{${serializeMath(node.children)}}`;
        case 'fraction':
          return `\\frac{${serializeMath(node.numerator)}}{${serializeMath(node.denominator)}}`;
        case 'radical':
          return `\\sqrt{${serializeMath(node.children)}}`;
        case 'link':
          return `[${serializeInline(node.children)}](${node.href})`;
        case 'image':
          return `![${node.alt}](${node.src})`;
      }
    })
    .join('');
}

export function documentSource(nodes: RenderNode[]): string {
  return serializeInline(nodes);
}
