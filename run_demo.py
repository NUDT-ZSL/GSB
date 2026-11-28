"""一键演示：生成 -> 全量运行 -> 中断续算 -> 全部验收（仅标准库）。"""

import shutil

from sre_relay.generator import write_outputs
from sre_relay.pipeline import run_full, run_resume
from sre_relay.snapshot import load_snapshot, write_snapshot
from sre_relay.verify import all_checks
import json
import os


def demo():
    data_dir = "data"
    full_dir = os.path.join("run", "full")
    resume_dir = os.path.join("run", "resume")
    shutil.rmtree("run", ignore_errors=True)

    records, ground_truth, policy = write_outputs(data_dir)
    full_result = run_full(full_dir, records, policy)

    # 截断到第 4 轮合并，模拟值班过程在聚类中途中断。
    snapshot = load_snapshot(full_dir)
    snapshot["merge_log"] = snapshot["merge_log"][:4]
    snapshot["stage"] = "interrupted"
    os.makedirs(resume_dir, exist_ok=True)
    write_snapshot(resume_dir, snapshot)
    resume_result = run_resume(resume_dir, records, policy)

    checks = all_checks(full_result, resume_result, ground_truth)
    passed = sum(1 for item in checks if item["passed"])
    report = {
        "total": len(checks),
        "passed": passed,
        "failed": len(checks) - passed,
        "checks": checks,
    }
    with open(os.path.join("run", "verification.json"), "w", encoding="utf-8") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2, sort_keys=True)

    totals = full_result["summary"]["totals"]
    print("=" * 60)
    print(f"全量与续算验收：{passed}/{len(checks)} 通过")
    print(f"告警 {totals['alerts_before']} -> 降噪后 {totals['alerts_after_reduction']}，"
          f"合格簇 {totals['qualified_clusters']}，歧义簇 {totals['ambiguous_clusters']}，"
          f"独立告警 {totals['independent_alerts']}，冲突 {totals['conflict_alerts']}")
    if passed != len(checks):
        raise SystemExit(1)


if __name__ == "__main__":
    demo()
