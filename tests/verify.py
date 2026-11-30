#!/usr/bin/env python3
"""验收入口: python3 tests/verify.py"""

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sigdiag.verify import run_verification  # noqa: E402

if __name__ == "__main__":
    workdir = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "artifacts", "verify"
    )
    report = run_verification(workdir)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    sys.exit(0 if report["passed"] else 1)
