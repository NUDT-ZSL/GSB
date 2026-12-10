// 为每块面板生成独立动态分块入口（Vite 据此拆分 12 个 panel chunk）。
import { writeFileSync, mkdirSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';
import { buildPanels } from './build-materials.mjs';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');
mkdirSync(join(root, 'src', 'panels'), { recursive: true });

for (const panel of buildPanels()) {
  const source = [
    `// 面板分块：${panel.name}（${panel.id}），由 scripts/build-panel-modules.mjs 生成。`,
    `import { renderPanelSkeleton } from './render-panel';`,
    ``,
    `export function render(container: HTMLElement): void {`,
    `  renderPanelSkeleton(${JSON.stringify(panel.id)}, container);`,
    `}`,
    ``,
  ].join('\n');
  writeFileSync(join(root, 'src', 'panels', `${panel.id}.ts`), source);
}

console.log(`generated ${buildPanels().length} panel modules`);
