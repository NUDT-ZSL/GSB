import path from 'node:path';
import { startServer } from '../core/server.js';

function getOption(name: string, fallback?: string): string | undefined {
  const args = process.argv.slice(2);
  const index = args.indexOf(name);
  if (index >= 0 && args[index + 1]) return args[index + 1];
  const inline = args.find((arg) => arg.startsWith(`${name}=`));
  return inline?.slice(name.length + 1) ?? fallback;
}

const repositoryRoot = path.resolve(path.dirname(new URL(import.meta.url).pathname), '..', '..');
const server = await startServer({
  host: getOption('--host', '127.0.0.1'),
  port: Number(getOption('--port', process.env.PORT ?? '4317')),
  releaseRoot: path.resolve(getOption('--release-root', path.join(process.cwd(), 'releases')) ?? path.join(process.cwd(), 'releases')),
  webRoot: path.resolve(getOption('--web-root', path.join(repositoryRoot, 'web')) ?? path.join(repositoryRoot, 'web')),
  distRoot: path.resolve(getOption('--dist-root', path.join(repositoryRoot, 'dist')) ?? path.join(repositoryRoot, 'dist')),
  manifestDir: getOption('--manifest-dir') ? path.resolve(getOption('--manifest-dir')!) : undefined,
  log: (message) => console.log(message),
});

const shutdown = async (signal: string) => {
  console.log(`Received ${signal}, shutting down...`);
  await server.close();
  process.exit(0);
};
process.on('SIGINT', () => void shutdown('SIGINT'));
process.on('SIGTERM', () => void shutdown('SIGTERM'));

console.log(`Demo: ${server.url}/?manifest=<releaseKey>&from=11&to=12`);
