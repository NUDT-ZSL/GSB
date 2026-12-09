import { contentDigest, publicationId, stableStringify } from "./canonical.js";
import {
  hostileCodes,
  MAX_BATCH_ITEMS,
  MAX_FINDINGS_PER_DECISION,
} from "./batch.js";
import { expectedControls, expectedHeadings, expectedImages, expectedLists, serializeListSignatures } from "./structure.js";
import type { ArtifactAuditResult, PublishPage } from "./artifact-audit.js";
import type {
  BatchVerdict,
  DecisionFinding,
  Manuscript,
  ManuscriptDecision,
  SessionEvidence,
} from "./types.js";

export interface DecisionContext {
  manuscripts: Manuscript[];
  pages: PublishPage[];
  sessions: SessionEvidence[];
  artifactAudit: ArtifactAuditResult;
  capReached: boolean;
}

export function buildDecisions(context: DecisionContext): BatchVerdict {
  const pageById = new Map(context.pages.map((page) => [page.manuscriptId, page]));
  const decisions: ManuscriptDecision[] = [];
  let truncatedDecisions = 0;

  for (const manuscript of context.manuscripts) {
    const page = pageById.get(manuscript.id);
    if (!page) {
      throw new Error(`Missing build page for ${manuscript.id}`);
    }
    const sessions = context.sessions.filter(
      (session) => session.manuscriptId === manuscript.id,
    );
    const findings = collectFindings(manuscript, sessions, context.artifactAudit);
    const truncated = Math.max(0, findings.length - MAX_FINDINGS_PER_DECISION);
    if (truncated > 0) {
      truncatedDecisions += 1;
    }
    const boundedFindings = findings.slice(0, MAX_FINDINGS_PER_DECISION);
    decisions.push({
      manuscriptId: manuscript.id,
      contentDigest: contentDigest(manuscript),
      disposition: boundedFindings.length > 0 ? "return" : "publish",
      findings: boundedFindings,
      findingsTruncated: truncated,
      publicationId: page.publicationId,
      publicationPath: page.path,
    });
  }

  decisions.sort((left, right) => left.manuscriptId.localeCompare(right.manuscriptId));
  const published = decisions.filter((decision) => decision.disposition === "publish");
  const returned = decisions.filter((decision) => decision.disposition === "return");
  const manuscriptsById = new Map(context.manuscripts.map((entry) => [entry.id, entry]));
  const compliantReturned = returned.filter(
    (decision) => (manuscriptsById.get(decision.manuscriptId)?.hostileMarkers ?? []).length === 0 &&
      hostileCodes(manuscriptsById.get(decision.manuscriptId) as Manuscript).length === 0,
  ).length;
  const falseReturnRate = decisions.length === 0 ? 0 : compliantReturned / decisions.length;
  const totalFindings = decisions.reduce(
    (count, decision) => count + decision.findings.length,
    0,
  );
  const decisionDigest = stableStringify(decisions);

  return {
    decision:
      compliantReturned === 0 && published.length > 0 && totalFindings <= MAX_BATCH_ITEMS * MAX_FINDINGS_PER_DECISION
        ? "publish"
        : "return",
    publishedCount: published.length,
    returnedCount: returned.length,
    compliantReturned,
    falseReturnRate,
    decisions,
    decisionDigest,
    recordCap: {
      maxDecisions: MAX_BATCH_ITEMS,
      maxFindingsPerDecision: MAX_FINDINGS_PER_DECISION,
      totalFindings,
      capReached:
        context.capReached ||
        truncatedDecisions > 0 ||
        decisions.length > MAX_BATCH_ITEMS ||
        totalFindings > MAX_BATCH_ITEMS * MAX_FINDINGS_PER_DECISION,
    },
  };
}

function collectFindings(
  manuscript: Manuscript,
  sessions: SessionEvidence[],
  artifactAudit: ArtifactAuditResult,
): DecisionFinding[] {
  const findingByKey = new Map<string, DecisionFinding>();
  const expectedHeadingJson = stableStringify(expectedHeadings(manuscript));
  const expectedListJson = serializeListSignatures(expectedLists(manuscript));
  const add = (finding: DecisionFinding, suffix?: string): void => {
    const key = `${finding.category}:${finding.code}`;
    const existing = findingByKey.get(key);
    if (!existing) {
      findingByKey.set(key, { ...finding });
      return;
    }
    if (suffix) {
      const addition = `${suffix}${finding.evidence ? ` ${finding.evidence}` : ""}`;
      const evidence = existing.evidence ?? "";
      existing.evidence = `${evidence ? `${evidence}; ` : ""}${addition}`.slice(0, 400);
    }
  };

  const hostile = hostileCodes(manuscript);
  if (hostile.length > 0) {
    const allZero = sessions.every(
      (session) =>
        session.scriptExecutionEventCount === 0 &&
        session.scriptElements === 0 &&
        session.inlineEventAttributes === 0 &&
        session.javascriptUrls === 0 &&
        session.externalRequestCount === 0,
    );
    add({
      category: "adversarial",
      code: "hostile-markup-quarantined",
      detail: `源稿含对抗标记，已隔离且不进入对外发布；浏览器执行/外联计数${allZero ? "为零" : "异常"}。`,
      evidence: hostile.join(","),
    });
  }

  if (sessions.length === 0) {
    add({
      category: "structure",
      code: "browser-observation-missing",
      detail: "该稿未取得任何真实浏览器会话证据。",
    });
  }

  for (const session of sessions) {
    const suffix = `${session.viewport}/${session.bandwidth}`;
    for (const entry of session.a11yNames) {
      if (entry.actual.trim() === "") {
        add({
          category: "a11y-name",
          code: "empty-accessible-name",
          detail: "图片替代文字或自制控件名称在无障碍树中为空。",
          evidence: `expected=${JSON.stringify(entry.expected)} actual=${JSON.stringify(entry.actual)}`,
        }, suffix);
      } else if (entry.actual.trim() !== entry.expected.trim()) {
        add({
          category: "a11y-name",
          code: "accessible-name-mismatch",
          detail: "图片替代文字或自制控件名称与稿件声明不一致。",
          evidence: `expected=${JSON.stringify(entry.expected)} actual=${JSON.stringify(entry.actual)}`,
        }, suffix);
      }
    }

    if (stableStringify(session.headings) !== expectedHeadingJson) {
      add({
        category: "structure",
        code: "heading-level-mismatch",
        detail: "标题名称或级别未按原稿呈现。",
      }, suffix);
    }
    if (session.listOutline !== expectedListJson) {
      add({
        category: "structure",
        code: "list-structure-mismatch",
        detail: "多级列表的层级、条目或顺序未按原稿呈现。",
      }, suffix);
    }

    for (const link of session.internalLinks) {
      if (!link.matched) {
        add({
          category: "link-target",
          code: "internal-anchor-miss",
          detail: `内部锚点未落到声明目标 ${link.targetId}。`,
          evidence: `hash=${link.hashAfterClick} visible=${link.targetVisible}`,
        }, suffix);
      }
    }
    for (const link of session.externalLinks) {
      if (!link.matched) {
        add({
          category: "link-target",
          code: "external-target-mismatch",
          detail: "外部来源链接目标与声明不一致。",
          evidence: `expected=${link.expected} actual=${link.actual}`,
        }, suffix);
      }
    }
    if (
      session.scriptExecutionEventCount > 0 ||
      session.scriptElements > 0 ||
      session.inlineEventAttributes > 0 ||
      session.javascriptUrls > 0
    ) {
      add({
        category: "adversarial",
        code: "script-execution-observed",
        detail: "检测到可执行脚本面。",
        evidence: `events=${session.scriptExecutionEventCount} elements=${session.scriptElements} attrs=${session.inlineEventAttributes} urls=${session.javascriptUrls}`,
      }, suffix);
    }
    if (!session.cspScriptRestricted) {
      add({
        category: "adversarial",
        code: "script-policy-not-restricted",
        detail: "页面未启用 script-src 'none' 的脚本执行限制。",
      }, suffix);
    }
    if (session.externalRequestCount > 0) {
      add({
        category: "adversarial",
        code: "external-request-observed",
        detail: "检测到外部主机请求。",
        evidence: `count=${session.externalRequestCount}`,
      }, suffix);
    }
    if (!session.provenanceMatched) {
      add({
        category: "artifact-leak",
        code: "provenance-mismatch",
        detail: "浏览器打开的页面与当前构建清单哈希不一致。",
      }, suffix);
    }
  }

  if (artifactAudit.debugMapCount > 0) {
    add({
      category: "artifact-leak",
      code: "debug-map-present",
      detail: "构建目录含可还原内部结构的调试映射文件。",
      evidence: `count=${artifactAudit.debugMapCount}`,
    });
  }
  if (artifactAudit.sourceMappingUrlCount > 0) {
    add({
      category: "artifact-leak",
      code: "source-mapping-reference",
      detail: "构建产物仍引用调试映射内容。",
      evidence: `count=${artifactAudit.sourceMappingUrlCount}`,
    });
  }
  if (artifactAudit.sourcePathLeakCount > 0) {
    add({
      category: "artifact-leak",
      code: "source-path-exposed",
      detail: "构建产物暴露源码路径或开发期配置标识。",
      evidence: `count=${artifactAudit.sourcePathLeakCount}`,
    });
  }
  if (!artifactAudit.manifestHashMatched || !artifactAudit.pagesMatched) {
    add({
      category: "artifact-leak",
      code: "build-manifest-mismatch",
      detail: "构建清单或页面哈希无法与当前托管产物对齐。",
    });
  }

  const namesExpected = [
    ...expectedImages(manuscript).map((image) => image.alt),
    ...expectedControls(manuscript).map((control) => control.label),
  ].filter((name) => name.trim() !== "");
  if (namesExpected.length === 0) {
    add({
      category: "a11y-name",
      code: "no-accessible-names-declared",
      detail: "稿件没有声明可用的图片替代文字或控件名称。",
    });
  }

  const actualNameCoverage = sessions.every((session) =>
    session.a11yNames.every((entry) => entry.actual.trim() !== ""),
  );
  if (!actualNameCoverage && sessions.length > 0) {
    add({
      category: "a11y-name",
      code: "incomplete-a11y-name-coverage",
      detail: "至少一个浏览器配置未从无障碍树取得完整名称。",
    });
  }

  return [...findingByKey.values()];
}
