import { launchChromium } from "../src/core/browser.js";
import { auditOfflinePackage } from "../src/core/browser-audit.js";

const launched = await launchChromium();
try {
  const result = await auditOfflinePackage(launched.browser);
  console.log(JSON.stringify(result, null, 2));
  if (!result.pass) {
    process.exitCode = 1;
  }
} finally {
  await launched.browser.close();
}
