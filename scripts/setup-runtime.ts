import { cpSync, existsSync, mkdtempSync, readdirSync, rmSync } from "node:fs";
import { execFileSync } from "node:child_process";
import { tmpdir } from "node:os";
import { join } from "node:path";

const rootDir = process.cwd();
const libRoot = join(rootDir, "runtime", "chromium-libs", "usr", "lib", "x86_64-linux-gnu");
const required = ["libnss3.so", "libnspr4.so", "libnssutil3.so", "libsmime3.so"];

if (required.every((name) => existsSync(join(libRoot, name)))) {
  console.log(JSON.stringify({ runtimeLibraries: "project", status: "ready" }));
  process.exit(0);
}
if (required.every((name) => existsSync(join("/usr/lib/x86_64-linux-gnu", name)))) {
  console.log(JSON.stringify({ runtimeLibraries: "system", status: "ready" }));
  process.exit(0);
}

const temporary = mkdtempSync(join(tmpdir(), "a11y-chromium-libs-"));
try {
  execFileSync("apt-get", ["download", "libnss3", "libnspr4"], {
    cwd: temporary,
    stdio: "inherit",
  });
  for (const file of readdirSync(temporary).filter((name) => name.endsWith(".deb"))) {
    execFileSync("dpkg-deb", ["-x", join(temporary, file), temporary], {
      stdio: "inherit",
    });
  }
  cpSync(join(temporary, "usr", "lib", "x86_64-linux-gnu"), libRoot, {
    recursive: true,
    force: true,
  });
  console.log(JSON.stringify({ runtimeLibraries: "project", status: "installed" }));
} finally {
  rmSync(temporary, { recursive: true, force: true });
}
