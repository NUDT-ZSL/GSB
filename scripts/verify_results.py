#!/usr/bin/env python3
"""Re-verify every complete run artifact under results/."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from wildlife_loader.reference import verify_result  # noqa: E402
from wildlife_loader.validation import parse_case  # noqa: E402


def main() -> int:
    results_dir = ROOT / "results"
    summary = []
    for path in sorted(results_dir.glob("*.json")):
        if path.name.endswith(".stdout.json") or path.name in {
            "verify-normal.json",
            "boundary-matrix.json",
            "reference-summary.json",
        }:
            continue
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or "parsed_view" not in data or "batches" not in data:
            continue
        case = parse_case(data["parsed_view"])
        audit = verify_result(case, data)
        summary.append(
            {
                "result": str(path.relative_to(ROOT)),
                "status": data.get("status"),
                "passed": audit["passed"],
                "checks": f"{audit['passed_check_count']}/{audit['check_count']}",
                "mismatches": audit["mismatches"],
            }
        )

    payload = {
        "ok": all(item["passed"] for item in summary),
        "result_count": len(summary),
        "summary": summary,
    }
    output = results_dir / "reference-summary.json"
    output.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))
    return 0 if payload["ok"] else 5


if __name__ == "__main__":
    raise SystemExit(main())
