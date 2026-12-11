import { startWorkbenchServer } from '../core/static-server.js';

const portArg = process.argv.find((arg) => arg.startsWith('--port='));
const port = Number(portArg?.split('=')[1] ?? process.env.PORT ?? 4231);
const host = process.env.HOST ?? '127.0.0.1';

const server = await startWorkbenchServer(port, host);
const address = server.address();
const actualPort = typeof address === 'object' && address ? address.port : port;
console.log(`裁定台已启动: http://${host}:${actualPort}/`);
console.log(`注记预览（密集）: http://${host}:${actualPort}/preview.html?sheet=release&density=dense`);
console.log('按 Ctrl+C 停止');

const shutdown = () => {
  server.close(() => process.exit(0));
  setTimeout(() => process.exit(0), 1000).unref();
};
process.on('SIGINT', shutdown);
process.on('SIGTERM', shutdown);
