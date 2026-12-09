import { CARRIER_IDS } from './types.js';
import { collapseWhitespace, normalizeLineEndings, stableHash } from './encoding.js';
import { parseHtmlFragment, htmlToText, walkNodes } from './html-parser.js';
import { extractFields } from './fields.js';
import { resolveLink, extractLinksFromText } from './links.js';
export const RULE_VERSION = 'clip-rep-priority-2026-12-v1';
export const REASON_LABELS = {
    'undeclared-source': '来源未声明：该粘贴包来自未登记的协作系统或外部来源，不得采信',
    'unsafe-link-scheme': '表示中存在 javascript:/vbscript: 等不可安全承载的链接协议',
    'external-destination': '采信表示携带站外去向链接',
    'internal-field-conflict': '同一份采信表示内部出现互相矛盾的部位编号或时段',
    'content-too-short': '采信表示可见内容过短，无法构成完整报修信息',
    'no-usable-representation': '粘贴包内没有可解释的文本或位图表示',
};
const DEFAULT_PRIORITY = ['text/html', 'text/plain', 'image/png', 'image/jpeg', 'image/gif', 'image/webp'];
export function priorityRank(mimeType, priority) {
    const exact = priority.indexOf(mimeType);
    if (exact !== -1)
        return exact;
    if (mimeType === 'text/html')
        return 0;
    if (mimeType === 'text/plain')
        return 1;
    if (mimeType.startsWith('image/'))
        return priority.length + 1;
    return priority.length + 2;
}
function interpretRepresentation(rep, siteOrigin, priority) {
    const rank = priorityRank(rep.mimeType, priority);
    if (rep.kind === 'html') {
        const parsed = parseHtmlFragment(rep.content ?? '');
        const text = htmlToText(parsed.nodes);
        const links = [];
        const images = [];
        walkNodes(parsed.nodes, (node) => {
            if (node.type !== 'element')
                return;
            if (node.tag === 'a' && node.attrs.href !== undefined) {
                links.push(resolveLink(node.attrs.href, rep.id, 'a', rep.baseUri, siteOrigin, undefined));
            }
            if (node.tag === 'img' && node.attrs.src !== undefined) {
                images.push(resolveLink(node.attrs.src, rep.id, 'img', rep.baseUri, siteOrigin, undefined));
            }
        });
        const compact = collapseWhitespace(text);
        const usable = compact.length > 0 || images.length > 0;
        return {
            repId: rep.id, mimeType: rep.mimeType, kind: rep.kind, rank, usable,
            degradeReason: usable ? undefined : '空富文本表示（解析后无可见文字或资源）',
            text, textLength: compact.length, fields: extractFields(text),
            links, images, maxNestingDepth: parsed.maxDepth,
        };
    }
    if (rep.kind === 'text') {
        const text = normalizeLineEndings(rep.content ?? '').trim();
        const compact = collapseWhitespace(text);
        const links = extractLinksFromText(rep, siteOrigin);
        const usable = compact.length > 0;
        return {
            repId: rep.id, mimeType: rep.mimeType, kind: rep.kind, rank, usable,
            degradeReason: usable ? undefined : '空文本表示（仅空白字符）',
            text, textLength: compact.length, fields: extractFields(text),
            links, images: [], maxNestingDepth: 0,
        };
    }
    const hasPayload = Boolean(rep.localPath || rep.fileName || (rep.content ?? '').length > 0);
    return {
        repId: rep.id, mimeType: rep.mimeType, kind: rep.kind, rank,
        usable: hasPayload,
        degradeReason: hasPayload ? undefined : '位图文件条目缺少可读取的文件内容',
        text: '', textLength: 0,
        fields: extractFields(''), links: [], images: [], maxNestingDepth: 0,
    };
}
function collectCrossContradictions(interpretations, chosen) {
    const fields = [
        { key: 'locationCode', label: '部位编号', pick: (i) => i.fields.locationCode },
        { key: 'appointmentSlot', label: '预约时段', pick: (i) => i.fields.appointmentSlot },
        { key: 'description', label: '故障描述', pick: (i) => i.fields.description },
    ];
    const result = [];
    for (const field of fields) {
        const items = interpretations
            .map((interp) => ({ repId: interp.repId, value: field.pick(interp) }))
            .filter((item) => item.value.length > 0);
        const distinct = [...new Set(items.map((item) => item.value))];
        if (distinct.length > 1 && chosen) {
            result.push({
                field: field.key,
                items,
                chosenRepId: chosen.repId,
                resolvedValue: field.pick(chosen) ?? distinct[0],
            });
        }
    }
    return result;
}
function buildLanding(rep, interp, reasons, offending) {
    const hasLinkViolation = offending.some((entry) => entry.type === 'unsafe-link-scheme' || entry.type === 'external-destination');
    const primaryCarrier = hasLinkViolation ? 'announcement-preview' : 'note-editor';
    return {
        representationId: rep.id,
        mimeType: rep.mimeType,
        primaryCarrier,
        carriers: [...CARRIER_IDS],
        reasons,
        offending,
    };
}
export function adjudicatePackage(pkg, batch) {
    const siteOrigin = batch.siteOrigin;
    const priority = batch.platformPriority?.length > 0 ? batch.platformPriority : DEFAULT_PRIORITY;
    const interpretations = pkg.representations.map((rep) => interpretRepresentation(rep, siteOrigin, priority));
    const usable = interpretations
        .filter((interp) => interp.usable)
        .sort((a, b) => a.rank - b.rank || interpretations.indexOf(a) - interpretations.indexOf(b));
    const chosenInterp = usable[0] ?? null;
    const chosenRep = chosenInterp ? pkg.representations.find((rep) => rep.id === chosenInterp.repId) ?? null : null;
    const sourceDeclared = Boolean(pkg.source?.declared);
    const reasons = [];
    const offending = [];
    if (!chosenInterp || !chosenRep) {
        reasons.push('no-usable-representation');
    }
    if (!sourceDeclared) {
        reasons.push('undeclared-source');
        if (chosenInterp && chosenRep) {
            for (const link of [...chosenInterp.links, ...chosenInterp.images]) {
                if (link.kind === 'external') {
                    offending.push({ type: 'external-destination', value: link.canonical, repId: link.repId, carrier: 'announcement-preview' });
                }
                else if (link.kind === 'unsafe') {
                    offending.push({ type: 'unsafe-link-scheme', value: link.canonical, repId: link.repId, carrier: 'announcement-preview' });
                }
                else if (link.kind === 'internal') {
                    // 仅当站内包装链接的解包查询串里嵌套了站外 origin 时，才作为包裹型越界记录。
                    for (const embedded of link.embeddedExternal) {
                        offending.push({ type: 'external-destination', value: embedded, repId: link.repId, carrier: 'announcement-preview' });
                    }
                }
            }
            if (chosenInterp.kind === 'bitmap') {
                offending.push({
                    type: 'undeclared-source',
                    value: chosenRep.fileName ?? chosenRep.localPath ?? chosenRep.id,
                    repId: chosenRep.id,
                    carrier: 'note-editor',
                });
            }
        }
    }
    if (sourceDeclared && chosenInterp && chosenRep) {
        for (const link of [...chosenInterp.links, ...chosenInterp.images]) {
            if (link.kind === 'unsafe') {
                reasons.push('unsafe-link-scheme');
                offending.push({ type: 'unsafe-link-scheme', value: link.canonical, repId: link.repId, carrier: 'announcement-preview' });
            }
        }
        if (chosenInterp.kind === 'text' || chosenInterp.kind === 'html') {
            if (chosenInterp.fields.allLocationCodes.length > 1) {
                reasons.push('internal-field-conflict');
                for (const code of chosenInterp.fields.allLocationCodes) {
                    offending.push({ type: 'internal-field-conflict', value: code, repId: chosenRep.id, carrier: 'note-editor' });
                }
            }
            if (chosenInterp.fields.allSlots.length > 1) {
                reasons.push('internal-field-conflict');
                for (const slot of chosenInterp.fields.allSlots) {
                    offending.push({ type: 'internal-field-conflict', value: slot, repId: chosenRep.id, carrier: 'note-editor' });
                }
            }
            if (chosenInterp.textLength < 8) {
                reasons.push('content-too-short');
                offending.push({
                    type: 'content-too-short',
                    value: chosenInterp.text.slice(0, 32) || '(empty)',
                    repId: chosenRep.id,
                    carrier: 'note-editor',
                });
            }
        }
    }
    const verdict = reasons.length > 0 ? 'reject' : 'accept';
    const contradictions = collectCrossContradictions(interpretations, chosenInterp);
    const visibleText = chosenInterp?.text ?? '';
    const allLinks = chosenInterp?.links ?? [];
    const allImages = chosenInterp?.images ?? [];
    const landing = verdict === 'reject' && chosenRep && chosenInterp
        ? buildLanding(chosenRep, chosenInterp, [...new Set(reasons)], offending)
        : null;
    const carrierText = {
        'note-editor': visibleText,
        'description-attribute': visibleText,
        'announcement-preview': visibleText,
    };
    const carrierLinks = {
        'note-editor': allLinks,
        'description-attribute': allLinks,
        'announcement-preview': allLinks,
    };
    const hashSource = [
        pkg.packageId,
        chosenInterp?.repId ?? '',
        visibleText,
        allLinks.map((link) => `${link.tag}:${link.canonical}`).join('|'),
        allImages.map((image) => `${image.tag}:${image.canonical}`).join('|'),
    ].join('\n');
    return {
        packageId: pkg.packageId,
        workOrderId: pkg.workOrderId ?? pkg.packageId,
        receivedAt: pkg.receivedAt,
        verdict,
        selectedRepresentationId: chosenInterp?.repId ?? null,
        selectedMimeType: chosenInterp?.mimeType ?? null,
        selectedKind: chosenInterp?.kind ?? null,
        sourceDeclared,
        sourceSystemId: pkg.source.systemId ?? '',
        sourceLabel: pkg.source.label,
        interpretations,
        visibleText,
        fields: chosenInterp?.fields ?? extractFields(''),
        links: allLinks,
        images: allImages,
        carrierText,
        carrierLinks,
        contradictions,
        landing,
        reasons: [...new Set(reasons)],
        adjudicationMs: 0,
        ruleVersion: RULE_VERSION,
        contentHash: stableHash(hashSource),
    };
}
export function runBatch(batch) {
    const startedAt = new Date(0).toISOString();
    const samples = [];
    const decisions = [];
    for (const pkg of batch.packages) {
        const start = performance.now();
        const decision = adjudicatePackage(pkg, batch);
        const ms = performance.now() - start;
        decision.adjudicationMs = ms;
        samples.push({ packageId: pkg.packageId, ms });
        decisions.push(decision);
    }
    const sorted = samples.map((sample) => sample.ms).sort((a, b) => a - b);
    const p95Index = Math.min(sorted.length - 1, Math.ceil(sorted.length * 0.95) - 1);
    return {
        batchId: batch.batchId,
        ruleVersion: RULE_VERSION,
        decisions,
        samples,
        p95Ms: sorted.length > 0 ? sorted[Math.max(0, p95Index)] : 0,
        maxMs: sorted.length > 0 ? sorted[sorted.length - 1] : 0,
        startedAt,
    };
}
export function decisionStableKey(decision) {
    return {
        packageId: decision.packageId,
        verdict: decision.verdict,
        selectedRepresentationId: decision.selectedRepresentationId,
        selectedMimeType: decision.selectedMimeType,
        sourceDeclared: decision.sourceDeclared,
        fields: decision.fields,
        links: decision.links.map((link) => ({ canonical: link.canonical, kind: link.kind })),
        images: decision.images.map((image) => ({ canonical: image.canonical, kind: image.kind })),
        contradictions: decision.contradictions,
        landing: decision.landing ? {
            representationId: decision.landing.representationId,
            primaryCarrier: decision.landing.primaryCarrier,
            carriers: decision.landing.carriers,
            reasons: decision.landing.reasons,
            offendingTypes: decision.landing.offending.map((entry) => entry.type),
        } : null,
        reasons: decision.reasons,
        contentHash: decision.contentHash,
    };
}
export { collapseWhitespace };
