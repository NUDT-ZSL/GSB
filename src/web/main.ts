import { auditFragment, mountAuditApi } from '../core/sanitizer';
import { runBatch, mountRawRender, unmountRawRender } from '../core/batchRunner';
import { detectHiddenScheme, classifyUrl } from '../core/policy';

mountAuditApi(window as unknown as Window & { __audit?: unknown });

const status = document.getElementById('status');
if (status) {
  status.dataset.engine = 'ready';
}

export { auditFragment };

Object.assign(window as unknown as Record<string, unknown>, {
  __runBatch: runBatch,
  __mountRawRender: mountRawRender,
  __unmountRawRender: unmountRawRender,
  __detectHiddenScheme: detectHiddenScheme,
  __classifyUrl: classifyUrl,
});
