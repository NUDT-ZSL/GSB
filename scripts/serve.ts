import { createWorkbenchServer } from "./server";

const args = process.argv.slice(2);
const readOption = (name: string, fallback: string): string => {
  const index = args.indexOf(name);
  return index >= 0 && args[index + 1] ? args[index + 1] : fallback;
};

const handle = await createWorkbenchServer({
  port: Number(readOption("--port", "4173")),
  shape: {
    bandwidthMbps: Number(readOption("--bandwidth", "5")),
    rttMs: Number(readOption("--rtt", "80"))
  }
});

const buildInfo = await fetch(`${handle.baseUrl}/api/build-info`)
  .then((response) => response.json())
  .catch(() => null);
console.log(
  `WORKBENCH_SERVER ${handle.baseUrl} build=${String((buildInfo as { buildId?: string } | null)?.buildId ?? "unknown")}`
);

const shutdown = (): void => {
  void handle.close().then(() => process.exit(0));
};
process.on("SIGINT", shutdown);
process.on("SIGTERM", shutdown);
