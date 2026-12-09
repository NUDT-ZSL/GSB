import { mountKioskShell } from "../kiosk/kiosk-shell";
import "../styles/kiosk.css";

const root = document.getElementById("kiosk-root");
if (root) {
  const bridge = mountKioskShell(root);
  const boot = window.__GSB_AUDIT_BOOT__;
  if (boot && boot.target === "kiosk.sandbox") {
    window.__GSB_AUDIT_RESULT__ = bridge.judgeSandboxMarkup(boot.input);
    document.documentElement.dataset.auditDone = "1";
  }
}
