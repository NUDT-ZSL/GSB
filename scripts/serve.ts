import { startArchiveServer } from "../src/server/archive-server.js";

const server = await startArchiveServer();
console.log(`historical map audit server listening at ${server.baseUrl}`);
console.log(`topic: ${server.baseUrl}/?round=manual&scale=base&viewport=desktop-1440x900&bandwidth=broadband`);

const shutdown = async (signal: string): Promise<void> => {
  console.log(`received ${signal}, closing server`);
  await server.close();
  process.exit(0);
};
process.on("SIGINT", () => void shutdown("SIGINT"));
process.on("SIGTERM", () => void shutdown("SIGTERM"));
