#!/usr/bin/env python3
"""泵房强制对齐流水线的端到端验收脚本。

用法（在工作目录或任意目录）：
    python tests/run_acceptance.py            # 使用 data/ 既有确定性数据集
    python tests/run_acceptance.py --regen    # 先重新生成全套语料（约 8 分钟）

流程：generate(缺数据时) -> align（逐段 worker，产出台账/清单/锚点/性能侧车）
      -> evaluate --assert（按题目口径计算全部指标）-> 独立复核并写
      artifacts/acceptance_report.json。任一硬性界限不满足则退出码为 1。
"""
from __future__ import annotations

import argparse
import json
import platform
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from pumpalign import paths  # noqa: E402
from pumpalign.store import LEDGER_HEADER  # noqa: E402


def run_step(title: str, cmd: list[str]) -> int:
    print(f"\n===== {title} =====")
    proc = subprocess.run(cmd, cwd=str(ROOT), text=True, capture_output=True)
    if proc.stdout:
        print(proc.stdout[-6000:])
    if proc.returncode != 0 and proc.stderr:
        print(proc.stderr[-4000:], file=sys.stderr)
    print(f"[step] {title} exit={proc.returncode}")
    return proc.returncode


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--regen", action="store_true",
                        help="重新生成确定性数据集后再验收")
    parser.add_argument("--skip-align", action="store_true",
                        help="跳过对齐（直接评估现有 outputs/）")
    args = parser.parse_args()

    py = sys.executable
    if args.regen or not paths.MANIFEST_PATH.exists():
        rc = run_step("生成数据集", [py, "main.py", "generate", "--scale", "full", "--force"])
        if rc != 0:
            return rc

    if not args.skip_align:
        rc = run_step("逐字词对齐与台账汇总", [py, "main.py", "align"])
        if rc != 0:
            return rc

    eval_rc = run_step("指标评估（--assert）", [py, "main.py", "evaluate", "--assert"])

    report_path = paths.EVAL_REPORT_PATH
    if not report_path.exists():
        print("evaluation_report.json 缺失", file=sys.stderr)
        return 2
    report = json.loads(report_path.read_text(encoding="utf-8"))

    # ---- 独立结构复核（不依赖 evaluate 内部结论） ----
    structural: dict[str, dict] = {}
    with open(paths.LEDGER_PATH, "r", encoding="utf-8-sig", newline="") as fh:
        header = fh.readline().rstrip("\r\n").split(",")
        ledger_rows = sum(1 for _ in fh)
    manifest = json.loads(paths.MANIFEST_PATH.read_text(encoding="utf-8"))
    structural["ledger_fixed_header"] = {
        "pass": header == LEDGER_HEADER, "expected": LEDGER_HEADER, "actual": header}
    structural["ledger_row_count_matches_manifest"] = {
        "pass": ledger_rows == manifest["total_tokens"],
        "ledger_rows": ledger_rows, "manifest_tokens": manifest["total_tokens"]}
    record_bytes = paths.LEDGER_PATH.stat().st_size + paths.RECORDS_PATH.stat().st_size
    structural["records_within_6MiB"] = {
        "pass": record_bytes <= 6 * 1024 * 1024, "bytes": record_bytes}
    for name, path in [("review_list", paths.REVIEW_LIST_PATH),
                       ("reliable_anchors", paths.ANCHORS_PATH),
                       ("roundtrip", paths.ROUNDTRIP_PATH),
                       ("tokenization", paths.TOKENIZATION_PATH)]:
        structural[f"artifact_{name}_exists"] = {"pass": path.exists(), "path": str(path)}
    roundtrip = json.loads(paths.ROUNDTRIP_PATH.read_text(encoding="utf-8"))
    structural["roundtrip_identical"] = {"pass": bool(roundtrip.get("ok")),
                                         "errors": roundtrip.get("errors", [])}

    perf = []
    for perf_path in sorted(paths.PERF_DIR.glob("*.json")):
        perf.append(json.loads(perf_path.read_text(encoding="utf-8")))
    max_ratio = max((p["ratio"] for p in perf), default=None)
    max_rss = max((p["peak_rss_mib"] for p in perf), default=None)
    structural["perf_strict_bounds"] = {
        "pass": bool(max_ratio is not None and max_ratio <= 0.5 and max_rss is not None
                     and max_rss <= 500.0),
        "max_time_ratio": max_ratio, "max_rss_mib": max_rss, "per_file": perf}

    criteria = report.get("criteria", {})
    required = [
        "word_boundary_ratio_ge_0.80",
        "word_boundary_median_max_ms_le_60",
        "keyword_moment_ratio_ge_0.85",
        "coverage_lowconf_combo_A",
        "review_list_ratio_le_0.20",
        "review_list_matches_ledger",
        "keyword_miss_rate_le_0.05",
        "keyword_anchor_guard",
        "content_consistency_ge_0.90",
        "perf_strict_0.5x_500MiB",
        "records_size_le_6MiB",
        "roundtrip_identical",
        "token_sequence_integrity",
        "ledger_fixed_header",
    ]
    gate_results = {name: bool(criteria.get(name, {}).get("pass")) for name in required}
    structural_pass = all(v["pass"] for v in structural.values()
                          if isinstance(v, dict) and "pass" in v)
    passed = bool(report.get("all_pass")) and all(gate_results.values()) and structural_pass

    acceptance = {
        "accepted": passed,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "root": str(ROOT),
        "dataset": report.get("dataset"),
        "metrics": report.get("metrics"),
        "gate_results": gate_results,
        "structural_checks": {k: {kk: vv for kk, vv in v.items() if kk != "per_file"}
                              for k, v in structural.items()},
        "evaluation_all_pass": report.get("all_pass"),
        "evaluate_exit_code": eval_rc,
    }
    paths.ARTIFACT_DIR.mkdir(parents=True, exist_ok=True)
    paths.ACCEPTANCE_REPORT_PATH.write_text(
        json.dumps(acceptance, ensure_ascii=False, indent=2), encoding="utf-8")

    print("\n===== 验收结论 =====")
    for name, ok in gate_results.items():
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}")
    for name, check in structural.items():
        if isinstance(check, dict) and "pass" in check:
            print(f"  [{'PASS' if check['pass'] else 'FAIL'}] structural:{name}")
    print(f"\nACCEPTED = {passed}")
    print(f"report: {paths.ACCEPTANCE_REPORT_PATH}")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
