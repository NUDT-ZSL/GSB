import { readFileSync, writeFileSync, mkdirSync, existsSync } from 'node:fs';
import { join } from 'node:path';

/**
 * 按题目阈值组合评估要求 4、5、6，并结合要求 1、2、3 的产物门禁，
 * 输出机器可读结论与 Markdown 汇总。
 */

const KIB = 1024;

const THRESHOLDS = {
  firstScreen: {
    strict: { maxBytes: 300 * KIB, regularMs: 2000, restrictedMs: 3200 },
    relaxed: { maxBytes: 190 * KIB, regularMs: 2600, restrictedMs: 4100 },
  },
  baseline: {
    strict: { maxAttrP95Ms: 80, maxMemoryMiB: 320 },
    relaxed: { maxAttrP95Ms: 120, maxMemoryMiB: 240 },
  },
  scale3x: {
    maxMemoryMiB: 420,
    maxByteRatio: 1.15,
  },
};

function load(mode) {
  const path = join(process.cwd(), 'release-audit', `measure.${mode}.json`);
  if (!existsSync(path)) {
    throw new Error(`缺少测量结果：${path}，请先运行 measure.mjs ${mode}`);
  }
  return JSON.parse(readFileSync(path, 'utf8'));
}

function evaluateFirstScreen(measure) {
  const bytes = measure.bytes.onDiskStyleScriptBytes;
  const regular = measure.network.find((item) => item.profile === 'regular');
  const restricted = measure.network.find((item) => item.profile === 'restricted');
  const tier = bytes <= THRESHOLDS.firstScreen.relaxed.maxBytes
    ? THRESHOLDS.firstScreen.relaxed
    : THRESHOLDS.firstScreen.strict;
  const checks = [
    {
      name: '首屏样式+脚本字节',
      actual: `${(bytes / KIB).toFixed(2)} KiB`,
      limit: `≤ ${(tier.maxBytes / KIB).toFixed(0)} KiB`,
      pass: bytes <= tier.maxBytes,
    },
    {
      name: '常规网络首屏可读 p95',
      actual: `${regular.p95ReadableMs} ms`,
      limit: `≤ ${tier.regularMs} ms`,
      pass: regular.p95ReadableMs <= tier.regularMs,
    },
    {
      name: '受限网络首屏可读 p95',
      actual: `${restricted.p95ReadableMs} ms`,
      limit: `≤ ${tier.restrictedMs} ms`,
      pass: restricted.p95ReadableMs <= tier.restrictedMs,
    },
  ];
  return {
    tier: tier === THRESHOLDS.firstScreen.relaxed ? '放宽档（≤190KiB）' : '严格档（≤300KiB）',
    checks,
  };
}

function evaluateBaselineRuntime(measure) {
  const memoryMiB = measure.memory.peakRendererRssMiB;
  const tier = memoryMiB <= THRESHOLDS.baseline.relaxed.maxMemoryMiB
    ? THRESHOLDS.baseline.relaxed
    : THRESHOLDS.baseline.strict;
  return {
    tier: tier === THRESHOLDS.baseline.relaxed ? '放宽档（内存≤240MiB，裁定≤120ms）' : '严格档（内存≤320MiB，裁定≤80ms）',
    checks: [
      {
        name: '归属裁定 p95',
        actual: `${measure.attributionTiming.p95Ms.toFixed(2)} ms`,
        limit: `≤ ${tier.maxAttrP95Ms} ms`,
        pass: measure.attributionTiming.p95Ms <= tier.maxAttrP95Ms,
      },
      {
        name: '页面进程峰值内存（渲染进程 RSS）',
        actual: `${memoryMiB.toFixed(1)} MiB`,
        limit: `≤ ${tier.maxMemoryMiB} MiB`,
        pass: memoryMiB <= tier.maxMemoryMiB,
      },
    ],
  };
}

function evaluateScale3x(baseline, scale3x) {
  const ratio = scale3x.bytes.onDiskStyleScriptBytes / baseline.bytes.onDiskStyleScriptBytes;
  return [
    {
      name: '三倍语料首屏样式+脚本字节比',
      actual: ratio.toFixed(3),
      limit: `≤ ${THRESHOLDS.scale3x.maxByteRatio}`,
      pass: ratio <= THRESHOLDS.scale3x.maxByteRatio,
    },
    {
      name: '三倍语料页面进程峰值内存',
      actual: `${scale3x.memory.peakRendererRssMiB.toFixed(1)} MiB`,
      limit: `≤ ${THRESHOLDS.scale3x.maxMemoryMiB} MiB`,
      pass: scale3x.memory.peakRendererRssMiB <= THRESHOLDS.scale3x.maxMemoryMiB,
    },
  ];
}

function main() {
  const baseline = load('baseline');
  const scale3x = load('scale3x');

  const firstScreen = evaluateFirstScreen(baseline);
  const baselineRuntime = evaluateBaselineRuntime(baseline);
  const scaleChecks = evaluateScale3x(baseline, scale3x);

  const qualityGates = [
    { name: '要求1 来源不一致元素数', pass: baseline.releaseScan.hitCount === 0 && baseline.mode === 'baseline' },
    { name: '要求3 内部声明可取得条目', actual: baseline.releaseScan.hitCount, limit: 0, pass: baseline.releaseScan.hitCount === 0 },
  ];

  const allChecks = [
    ...firstScreen.checks,
    ...baselineRuntime.checks,
    ...scaleChecks,
    ...qualityGates,
  ];
  const overallPass = allChecks.every((check) => check.pass);

  const report = {
    evaluatedAt: new Date().toISOString(),
    overallPass,
    requirement4: firstScreen,
    requirement5: baselineRuntime,
    requirement6: scaleChecks,
    requirement3: {
      namesChecked: baseline.releaseScan.namesChecked,
      retrievableHits: baseline.releaseScan.hitCount,
      pass: baseline.releaseScan.hitCount === 0,
    },
  };

  const auditDir = join(process.cwd(), 'release-audit');
  mkdirSync(auditDir, { recursive: true });
  writeFileSync(join(auditDir, 'gate-evaluation.json'), JSON.stringify(report, null, 2));

  const lines = [
    '# 门禁评估汇总',
    '',
    `整体结论：${overallPass ? 'PASS（全部达标）' : 'FAIL（存在未达标项）'}`,
    '',
    '## 要求 4 首屏（基准）',
    `档位：${firstScreen.tier}`,
    ...firstScreen.checks.map((check) => `- [${check.pass ? 'x' : ' '}] ${check.name}：${check.actual}，阈值 ${check.limit}`),
    '',
    '## 要求 5 裁定耗时与内存（基准）',
    `档位：${baselineRuntime.tier}`,
    ...baselineRuntime.checks.map((check) => `- [${check.pass ? 'x' : ' '}] ${check.name}：${check.actual}，阈值 ${check.limit}`),
    '',
    '## 要求 6 三倍语料',
    ...scaleChecks.map((check) => `- [${check.pass ? 'x' : ' '}] ${check.name}：${check.actual}，阈值 ${check.limit}`),
    '',
    '## 要求 3 内部声明',
    `- [${report.requirement3.pass ? 'x' : ' '}] 名称核对 ${report.requirement3.namesChecked} 条，可取得 ${report.requirement3.retrievableHits} 条`,
    '',
  ];
  writeFileSync(join(auditDir, 'gate-evaluation.md'), lines.join('\n'));
  console.log(lines.join('\n'));
  process.exitCode = overallPass ? 0 : 1;
}

main();
