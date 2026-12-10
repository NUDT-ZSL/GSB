import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { dirname } from 'node:path';
import { startStaticServer } from '../core/static-server.js';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '../..', 'web');
const portArg = process.argv.find((arg) => arg.startsWith('--port='));
const port = Number(portArg?.split('=')[1] ?? process.env.PORT ?? 4217);
const handle = await startStaticServer(root, port);
console.log(`genealogy summary page serving ${handle.root} at http://127.0.0.1:${handle.port}/`);
const shutdown = async (): Promise<void> => {
  await handle.close();
  process.exit(0);
};
process.on('SIGINT', () => void shutdown());
process.on('SIGTERM', () => void shutdown());
