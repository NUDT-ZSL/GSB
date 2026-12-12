#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--scale", default="smoke")
    args = parser.parse_args()

    report: dict[str, object] = {"scale": args.scale, "profiles": {}}
    ok = True
    for profile_dir in sorted(path for path in args.root.iterdir() if path.is_dir()):
        verification_path = profile_dir / "verification.json"
        summary_path = profile_dir / "run_summary.json"
        if not verification_path.exists() or not summary_path.exists():
            continue
        verification = json.loads(verification_path.read_text(encoding="utf-8"))
        summary = json.loads(summary_path.read_text(encoding="utf-8"))
        performance = verification["checks"]["performance"]
        profile_ok = bool(verification.get("pass")) and all(
            value for key, value in performance.items() if key.endswith("_pass")
        )
        ok = ok and profile_ok
        report["profiles"][profile_dir.name] = {
            "pass": profile_ok,
            "verification_pass": verification.get("pass"),
            "problem_count": verification.get("problem_count"),
            "latency_p95_ms": performance.get("p95_ms"),
            "latency_p99_ms": performance.get("p99_ms"),
            "peak_rss_mib": performance.get("peak_rss_mib"),
            "retention_ratio": performance.get("retention_ratio"),
            "status_counts": summary.get("status_counts"),
        }
    report["ok"] = ok
    (args.root / "aggregated_acceptance.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if ok else 2


if __name__ == "__main__":
    raise SystemExit(main())
