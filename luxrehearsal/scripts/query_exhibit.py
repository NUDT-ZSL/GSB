#!/usr/bin/env python3
"""按展项主键回查报告中的完整推理链。

用法：
  python scripts/query_exhibit.py EX-A2
  python scripts/query_exhibit.py EX-A2 --report reports/report.json --section chain
  python scripts/query_exhibit.py --list
"""

from __future__ import annotations

import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="按展项回查 luxeval 报告推理链")
    parser.add_argument("exhibit_id", nargs="?", help="展项编号，如 EX-A2")
    parser.add_argument("--report", default=os.path.join(ROOT, "reports", "report.json"))
    parser.add_argument("--section", choices=["chain", "dossier", "risk", "diff"], default="dossier")
    parser.add_argument("--list", action="store_true", help="列出全部展项与风险等级")
    args = parser.parse_args(argv)

    with open(args.report, "r", encoding="utf-8") as handle:
        report = json.load(handle)
    dossiers = report["exhibit_dossiers"]

    if args.list or not args.exhibit_id:
        for eid, dossier in dossiers.items():
            risk = dossier["risk"]
            print(f"{eid:8s} {risk['risk_level_label']}({risk['risk_level']}) "
                  f"score={risk['risk_score']:>6}  {dossier['name']}")
        return 0

    if args.exhibit_id not in dossiers:
        print(f"展项 {args.exhibit_id} 不在报告中；可用：{', '.join(dossiers)}", file=sys.stderr)
        return 2

    dossier = dossiers[args.exhibit_id]
    if args.section == "chain":
        for line in dossier["reasoning_chain"]:
            print(f"- {line}")
    elif args.section == "risk":
        print(json.dumps(dossier["risk"], ensure_ascii=False, indent=2))
    elif args.section == "diff":
        print(json.dumps(dossier["baseline_diff"], ensure_ascii=False, indent=2))
    else:
        print(json.dumps(dossier, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
