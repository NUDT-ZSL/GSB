import { mountConfigPage } from "../config/config-page";
import "../styles/config.css";

const root = document.getElementById("app");
if (root) {
  void mountConfigPage(root).then((api) => {
    const boot = window.__GSB_AUDIT_BOOT__;
    if (boot && boot.target === "config.attribute") {
      window.__GSB_AUDIT_RESULT__ = api.handleConfigAttribute(boot.input);
      document.documentElement.dataset.auditDone = "1";
    }
  });
}
