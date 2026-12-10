import type { SafeEntryModel, RenderNode } from './types.js';

function renderNode(node: RenderNode, ownerDocument: Document): Node {
  switch (node.kind) {
    case 'text':
      return ownerDocument.createTextNode(node.value);

    case 'math': {
      const element = ownerDocument.createElement('span');
      element.className = 'math';
      for (const child of node.children) element.appendChild(renderNode(child, ownerDocument));
      return element;
    }

    case 'strong': {
      const element = ownerDocument.createElement('strong');
      for (const child of node.children) element.appendChild(renderNode(child, ownerDocument));
      return element;
    }

    case 'sub': {
      const element = ownerDocument.createElement('sub');
      for (const child of node.children) element.appendChild(renderNode(child, ownerDocument));
      return element;
    }

    case 'sup': {
      const element = ownerDocument.createElement('sup');
      for (const child of node.children) element.appendChild(renderNode(child, ownerDocument));
      return element;
    }

    case 'fraction': {
      const element = ownerDocument.createElement('span');
      element.className = 'fraction';
      const numerator = ownerDocument.createElement('span');
      numerator.className = 'fraction-numerator';
      for (const child of node.numerator) numerator.appendChild(renderNode(child, ownerDocument));
      const denominator = ownerDocument.createElement('span');
      denominator.className = 'fraction-denominator';
      for (const child of node.denominator) denominator.appendChild(renderNode(child, ownerDocument));
      element.append(numerator, denominator);
      return element;
    }

    case 'radical': {
      const element = ownerDocument.createElement('span');
      element.className = 'radical';
      const sign = ownerDocument.createElement('span');
      sign.className = 'radical-sign';
      sign.textContent = '√';
      const body = ownerDocument.createElement('span');
      body.className = 'radical-body';
      for (const child of node.children) body.appendChild(renderNode(child, ownerDocument));
      element.append(sign, body);
      return element;
    }

    case 'link': {
      const element = ownerDocument.createElement('a');
      element.className = `render-link link-${node.role}`;
      element.dataset.linkRole = node.role;
      element.setAttribute('href', node.href);
      if (/^https?:\/\//i.test(node.href)) element.setAttribute('rel', 'noreferrer noopener');
      for (const child of node.children) element.appendChild(renderNode(child, ownerDocument));
      return element;
    }

    case 'image': {
      const element = ownerDocument.createElement('img');
      element.className = 'content-image';
      element.setAttribute('src', node.src);
      element.setAttribute('alt', node.alt);
      element.loading = 'eager';
      element.decoding = 'sync';
      element.referrerPolicy = 'no-referrer';
      return element;
    }
  }
}

export function renderAcceptedCard(model: SafeEntryModel, ownerDocument: Document): HTMLElement {
  const card = ownerDocument.createElement('article');
  card.className = 'entry-card accepted-card';
  card.dataset.entryId = model.id;
  card.dataset.verdict = 'accepted';
  card.dataset.bankId = model.bankId;

  const header = ownerDocument.createElement('header');
  header.className = 'card-header';

  const titleGroup = ownerDocument.createElement('div');
  titleGroup.className = 'card-title-group';
  const entryId = ownerDocument.createElement('span');
  entryId.className = 'entry-id';
  entryId.textContent = model.id;
  const provider = ownerDocument.createElement('span');
  provider.className = 'provider';
  provider.textContent = model.provider;
  const badge = ownerDocument.createElement('span');
  badge.className = 'verdict-badge accepted-badge';
  badge.textContent = '采信上线';
  titleGroup.append(entryId, provider, badge);

  const links = ownerDocument.createElement('nav');
  links.className = 'reference-links';
  links.setAttribute('aria-label', '题目与来源去向');

  const questionLink = ownerDocument.createElement('a');
  questionLink.className = 'reference-link question-link';
  questionLink.dataset.linkRole = 'question';
  questionLink.setAttribute('href', model.questionUrl);
  questionLink.textContent = `题目编号 ${model.questionNumber}`;

  const analysisLink = ownerDocument.createElement('a');
  analysisLink.className = 'reference-link analysis-link';
  analysisLink.dataset.linkRole = 'analysis';
  analysisLink.setAttribute('href', model.analysisUrl);
  analysisLink.textContent = '解析去向';

  const sourceLink = ownerDocument.createElement('a');
  sourceLink.className = 'reference-link source-link';
  sourceLink.dataset.linkRole = 'source';
  sourceLink.setAttribute('href', model.sourceUrl);
  sourceLink.textContent = '题库来源';
  if (/^https?:\/\//i.test(model.sourceUrl)) sourceLink.setAttribute('rel', 'noreferrer noopener');

  links.append(questionLink, analysisLink, sourceLink);
  header.append(titleGroup, links);

  const body = ownerDocument.createElement('div');
  body.className = 'card-body';
  for (const block of model.blocks) {
    const section = ownerDocument.createElement('section');
    section.className = `content-block block-${block.role}`;
    section.dataset.blockId = block.id;
    section.dataset.blockRole = block.role;
    for (const node of block.nodes) section.appendChild(renderNode(node, ownerDocument));
    body.appendChild(section);
  }

  const footer = ownerDocument.createElement('footer');
  footer.className = 'card-footer';
  footer.textContent = `题库编号 ${model.bankId} · 已按受控标记渲染`;

  card.append(header, body, footer);
  return card;
}

export function renderRejectedCard(
  entry: { id: string; bankId: string; provider: string; blocks: Array<{ id: string; role: string; text?: string }> },
  result: { issues: Array<{ code: string; category: string; message: string; providerHint: string; evidence: string; location: { field: string; path?: string; line: number; column: number; start: number; end: number; token?: string } }> },
  ownerDocument: Document,
): HTMLElement {
  const card = ownerDocument.createElement('article');
  card.className = 'entry-card rejected-card';
  card.dataset.entryId = entry.id;
  card.dataset.verdict = 'rejected';
  card.dataset.bankId = entry.bankId;

  const header = ownerDocument.createElement('header');
  header.className = 'card-header';
  const titleGroup = ownerDocument.createElement('div');
  titleGroup.className = 'card-title-group';
  const entryId = ownerDocument.createElement('span');
  entryId.className = 'entry-id';
  entryId.textContent = entry.id;
  const provider = ownerDocument.createElement('span');
  provider.className = 'provider';
  provider.textContent = entry.provider;
  const badge = ownerDocument.createElement('span');
  badge.className = 'verdict-badge rejected-badge';
  badge.textContent = '退回改写';
  titleGroup.append(entryId, provider, badge);
  header.appendChild(titleGroup);

  const issueList = ownerDocument.createElement('ol');
  issueList.className = 'issue-list';
  for (const issue of result.issues) {
    const item = ownerDocument.createElement('li');
    item.className = `issue-item issue-${issue.code.toLowerCase()}`;
    item.dataset.issueCode = issue.code;

    const head = ownerDocument.createElement('div');
    head.className = 'issue-head';
    const category = ownerDocument.createElement('span');
    category.className = `issue-category category-${issue.code.toLowerCase()}`;
    category.textContent = issue.category;
    const code = ownerDocument.createElement('span');
    code.className = 'issue-code';
    code.textContent = issue.code;
    head.append(category, code);

    const message = ownerDocument.createElement('p');
    message.className = 'issue-message';
    message.textContent = issue.message;

    const location = ownerDocument.createElement('div');
    location.className = 'issue-location';
    const locationText = ownerDocument.createElement('span');
    locationText.textContent = `定位：${issue.location.field}${issue.location.path ? ` · ${issue.location.path}` : ''} · 第 ${issue.location.line} 行第 ${issue.location.column} 列 · 偏移 ${issue.location.start}-${issue.location.end}`;
    const token = ownerDocument.createElement('code');
    token.className = 'location-token';
    token.textContent = issue.location.token ?? issue.evidence;
    location.append(locationText, token);

    const hint = ownerDocument.createElement('p');
    hint.className = 'provider-hint';
    hint.textContent = `提供方处理：${issue.providerHint}`;

    item.append(head, message, location, hint);
    issueList.appendChild(item);
  }

  const details = ownerDocument.createElement('details');
  details.className = 'raw-source-details';
  const summary = ownerDocument.createElement('summary');
  summary.textContent = '查看该条原始文本（仅作安全转义展示）';
  details.appendChild(summary);
  for (const block of entry.blocks) {
    if (typeof block.text !== 'string') continue;
    const pre = ownerDocument.createElement('pre');
    pre.className = 'raw-source';
    pre.dataset.blockId = block.id;
    pre.textContent = block.text;
    details.appendChild(pre);
  }

  card.append(header, issueList, details);
  return card;
}
