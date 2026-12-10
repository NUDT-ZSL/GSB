import { runScenario } from './scenario-runner.mjs';
import { summarizeScenario } from './analyze.mjs';

const scale = process.argv[2] ?? 'baseline';
const networkId = process.argv[3] ?? 'normal';
const viewportId = process.argv[4] ?? 'tablet';
const orderId = process.argv[5] ?? 'declared';

const result = await runScenario({ scale, networkId, viewportId, orderId });
const summary = summarizeScenario(result);
console.log(JSON.stringify(summary, null, 2));
console.log('resources', result.resources.length, 'cls entries', result.clsEntries.length, 'console', result.consoleErrors);
