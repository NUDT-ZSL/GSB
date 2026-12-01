#!/usr/bin/env python3
"""验收入口：python3 tests/verify.py"""

import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from gsb.verify import run_verification  # noqa: E402
from gsb.io_utils import write_json  # noqa: E402


if __name__ == "__main__":
    workdir = os.path.join(ROOT, "artifacts", "verify_runs")
    report = run_verification(ROOT, workdir=workdir)
    write_json(os.path.join(workdir, "verify_report.json"), report)
    print(json.dumps({"passed": report["passed"],
                      "checks_total": len(report["checks"]),
                      "checks_passed": sum(1 for c in report["checks"] if c["passed"]),
                      "counts": report["counts"]}, ensure_ascii=False, indent=2))
    for check in report["checks"]:
        if not check["passed"]:
            print(f"[FAIL] {check['name']}: {check['detail']}")
    sys.exit(0 if report["passed"] else 1)
