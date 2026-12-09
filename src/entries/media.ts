import { mountMediaPage } from "../media/media-page";
import "../styles/media.css";

const root = document.getElementById("app");
if (root) {
  void mountMediaPage(root).then((api) => {
    const boot = window.__GSB_AUDIT_BOOT__;
    if (boot && boot.target === "media.fragment") {
      window.__GSB_AUDIT_RESULT__ = api.handleMediaFragment(boot.input);
      document.documentElement.dataset.auditDone = "1";
    } else if (boot && boot.target === "media.manifest") {
      window.__GSB_AUDIT_RESULT__ = api.handleMediaManifest(boot.input);
      document.documentElement.dataset.auditDone = "1";
    }
  });
}
