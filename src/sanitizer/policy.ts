export const ALLOWED_TAGS = new Set([
  'a', 'b', 'blockquote', 'br', 'caption', 'code', 'col', 'colgroup', 'dd', 'del',
  'div', 'dl', 'dt', 'em', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'hr', 'i', 'img',
  'ins', 'li', 'ol', 'p', 'pre', 'q', 'span', 'strong', 'sub', 'sup', 'table',
  'tbody', 'td', 'tfoot', 'th', 'thead', 'tr', 'u', 'ul',
]);

export const DROP_TAGS = new Set([
  'script', 'style', 'iframe', 'object', 'embed', 'applet', 'form', 'input',
  'button', 'select', 'option', 'textarea', 'link', 'meta', 'base', 'title',
  'head', 'body', 'html', 'frame', 'frameset', 'template', 'slot', 'portal',
  'math', 'svg', 'noscript', 'noembed', 'noframes',
]);

export const ALLOWED_ATTRS = new Set([
  'href', 'title', 'alt', 'colspan', 'rowspan', 'start', 'type', 'value',
  'width', 'height', 'cite', 'datetime', 'class', 'id',
]);

export const URI_ATTRS = new Set(['href', 'cite', 'src']);

export const SAFE_STYLE_PROPS = new Set([
  'color', 'background-color', 'font-weight', 'font-style', 'text-align',
  'text-decoration', 'border', 'border-color', 'border-style', 'border-width',
  'padding', 'margin', 'width', 'height', 'vertical-align', 'white-space',
  'line-height', 'font-size',
]);

export const FORBIDDEN_URI_SCHEMES = [
  'javascript:', 'vbscript:', 'data:', 'file:', 'about:', 'blob:',
  'livescript:', 'mocha:',
];

export const STYLE_FORBIDDEN = /url\s*\(|expression|@import|javascript:|vbscript:|behavior\s*:|bind:|-moz-binding/i;

export const OUTBOUND_HOST_HINT = /(?:https?:)?\/\/|\/\/|\b[a-z0-9-]+\.(?:com|net|org|cn|io|xyz|top|ru|info|biz|me|cc|tv)\b/i;
