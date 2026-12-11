import { execFileSync } from 'node:child_process';

/**
 * 一键流水线：类型检查 -> 单测 -> 双规模构建 -> 真实浏览器验证 ->
 * 性能/内存测量 -> 发布审计 -> 门禁评估。
 * 依赖运行环境已提供 Chromium（必要时通过 LD_LIBRARY_PATH 指向本地 NSS/NSPR）。
 */

const run = (command, args, env = {}) => {
  console.log(`\n$ ${command} ${args.join(' ')}`);
  execFileSync(command, args, {
    stdio: 'inherit',
    env: { ...process.env, ...env },
  });
};

const npx = (args, env) => run('npx', args, env);
const node = (args, env) => run('node', args, env);

const iterations = process.env.MEASURE_ITERATIONS ?? '21';

npx(['tsc', '--noEmit']);
npx(['vitest', 'run']);

for (const mode of ['baseline', 'scale3x']) {
  npx(['vite', 'build', '--mode', mode]);
  node(['scripts/browser-verify.mjs'], { PORT: '4184' });
  node(['scripts/measure.mjs', mode], {
    PORT: '4183',
    MEASURE_ITERATIONS: iterations,
  });
  node(['scripts/release-audit.mjs', mode]);
}

node(['scripts/evaluate-gates.mjs']);
console.log('\n全部流水线步骤完成。');
