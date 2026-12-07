#!/usr/bin/env python3
"""验收脚本：内嵌真值核对、循环依赖与容量边界分支、重跑与续作比对。"""
from __future__ import annotations

import json
import sys
import tempfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from recovery import pipeline  # noqa: E402
from recovery.dag import build_and_sort  # noqa: E402
from recovery.generator import generate  # noqa: E402
from recovery.parser import normalized_bytes, parse_storage_view  # noqa: E402

SAMPLES = ROOT / "samples"
NORMAL_SEEDS = (7, 42, 1234)

CHECKS = []


def check(name, condition, detail=""):
    CHECKS.append((name, bool(condition), detail))
    mark = "PASS" if condition else "FAIL"
    print(f"[{mark}] {name}" + (f" -- {detail}" if detail and not condition else ""))


def load_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def strip_volatile(report):
    return {k: v for k, v in report.items() if k not in ("interrupted", "resume_info")}


def main():
    tmp = Path(tempfile.mkdtemp(prefix="recovery_accept_"))

    # ---- 样本生成（固定种子，可复现） ----
    for seed in NORMAL_SEEDS:
        generate(seed, SAMPLES / f"seed_{seed}", "normal")
    generate(100, SAMPLES / "cycle", "cycle")
    generate(200, SAMPLES / "boundary", "boundary")
    generate(300, SAMPLES / "corrupt", "corrupt")
    check("样本生成", all((SAMPLES / d / "truth.json").exists()
                          for d in ["seed_7", "seed_42", "seed_1234",
                                    "cycle", "boundary", "corrupt"]))

    # ---- 正常样本：内嵌真值核对 ----
    for seed in NORMAL_SEEDS:
        sample = SAMPLES / f"seed_{seed}"
        truth = load_json(sample / "truth.json")
        report = pipeline.run(sample, tmp / f"run_{seed}.db")
        check(f"seed={seed} 受影响分片集合与负载基线",
              report["events"] == truth["events"])
        check(f"seed={seed} 不可恢复/单副本分片分类",
              report["final_classification"] == truth["final"])
        check(f"seed={seed} 拓扑排序序列",
              report["topo_order"] == truth["topo_order"])
        check(f"seed={seed} 容量缺口估算表",
              report["estimate_table"] == truth["capacity_rows"])
        check(f"seed={seed} 裁决步骤集合",
              [d["step_id"] for d in report["adjudications"]]
              == truth["adjudicated_steps"])
        check(f"seed={seed} 适用边界标注",
              bool(report["final_classification"]["unrecoverable"])
              == any("不可恢复" in n for n in report["applicability"]))

    # ---- 解析确定性：同一输入多次解析逐字节一致 ----
    view1, _ = parse_storage_view(SAMPLES / "seed_7" / "shards.json",
                                  SAMPLES / "seed_7" / "nodes.json")
    view2, _ = parse_storage_view(SAMPLES / "seed_7" / "shards.json",
                                  SAMPLES / "seed_7" / "nodes.json")
    check("解析结果逐字节一致", normalized_bytes(view1) == normalized_bytes(view2))

    # ---- 不一致样本：逐条指出字段缺失或取值矛盾 ----
    _, cissues = parse_storage_view(SAMPLES / "corrupt" / "shards.json",
                                    SAMPLES / "corrupt" / "nodes.json")
    keywords = load_json(SAMPLES / "corrupt" / "truth.json")["expected_issue_keywords"]
    missing = [kw for kw in keywords if not any(kw in i for i in cissues)]
    check("不一致分片清单覆盖全部问题", not missing, f"缺失: {missing}")

    # ---- 循环依赖：定位成环路径并拒绝容量模拟 ----
    cycle_report = pipeline.run(SAMPLES / "cycle", tmp / "cycle.db")
    err_text = " ".join(cycle_report["dag_errors"])
    members = load_json(SAMPLES / "cycle" / "truth.json")["expected_cycle_members"]
    check("循环依赖定位成环路径",
          "成环" in err_text and all(m in err_text for m in members), err_text)
    check("成环拒绝进入容量模拟",
          cycle_report.get("refused") is True and "estimate_table" not in cycle_report)
    _, dep_errors = build_and_sort([
        {"step_id": "A", "depends_on": ["A"]},
        {"step_id": "B", "depends_on": ["X9"]},
    ])
    check("自依赖与未知前置检测",
          any("自依赖" in e for e in dep_errors)
          and any("未知" in e for e in dep_errors))

    # ---- 容量边界样本：降级/限流裁决分支 ----
    boundary = SAMPLES / "boundary"
    breport = pipeline.run(boundary, tmp / "boundary.db")
    bmanual = {s["step_id"]: s for s in load_json(boundary / "manual.json")["steps"]}
    bdec = {d["step_id"]: d for d in breport["adjudications"]}
    check("边界样本限流分支（关键影像）",
          bdec.get("R02", {}).get("action") == "throttle")
    check("边界样本降级分支（非关键传感器）",
          bdec.get("R03", {}).get("action") == "degrade_readonly"
          and bdec["R03"]["granularity"] == "node:N1/type:sensor")
    throttle_ok = all(
        -(-bmanual[d["step_id"]]["write_bytes"] // d["throttle_bps"])
        <= bmanual[d["step_id"]]["max_duration_sec"]
        for d in breport["adjudications"] if d["action"] == "throttle"
    )
    check("限流后步骤满足手册最大完成时长", throttle_ok)
    check("关键度调整步骤先后并记录理由",
          any("R05" in a["reason"] for a in breport["adjustments"]))
    check("超容量步骤被拒绝",
          any(r["step_id"] == "R04" for r in breport["rejected_steps"]))

    # 时间线同节点区间不冲突
    def ts(entry, key):
        return datetime.fromisoformat(entry[key].replace("Z", "+00:00"))

    overlap_free = True
    by_node = {}
    for entry in breport["timeline"]:
        by_node.setdefault(entry["target_node"], []).append(entry)
    for entries in by_node.values():
        entries.sort(key=lambda e: ts(e, "start"))
        for prev, cur in zip(entries, entries[1:]):
            if ts(cur, "start") < ts(prev, "end"):
                overlap_free = False
    check("时间线相邻步骤区间不冲突", overlap_free)

    # ---- 重跑确定性：报告逐字节一致 ----
    r1 = pipeline.run(SAMPLES / "seed_42", tmp / "det1.db")
    r2 = pipeline.run(SAMPLES / "seed_42", tmp / "det2.db")
    check("重跑报告逐字节一致",
          json.dumps(r1, ensure_ascii=False, sort_keys=True)
          == json.dumps(r2, ensure_ascii=False, sort_keys=True))

    # ---- 中断续作：从最近已完成步骤续作且不重复执行 ----
    full = pipeline.run(SAMPLES / "seed_42", tmp / "full.db")
    part = pipeline.run(SAMPLES / "seed_42", tmp / "resume.db", stop_after=2)
    check("中断模拟", part.get("interrupted") is True)
    resumed = pipeline.run(SAMPLES / "seed_42", tmp / "resume.db", resume=True)
    check("续作跳过已完成步骤",
          resumed.get("resume_info", {}).get("skipped_completed") == 2)
    check("续作前快照一致性核对",
          resumed.get("resume_info", {}).get("snapshot_consistent") is True)
    check("续作结果与一次完成一致",
          json.dumps(strip_volatile(full), ensure_ascii=False, sort_keys=True)
          == json.dumps(strip_volatile(resumed), ensure_ascii=False, sort_keys=True))

    # ---- 续作前节点状态版本变化核对 ----
    nodes_path = SAMPLES / "seed_42" / "nodes.json"
    original = nodes_path.read_text(encoding="utf-8")
    pipeline.run(SAMPLES / "seed_42", tmp / "ver.db", stop_after=1)
    try:
        doc = load_json(nodes_path)
        doc["version"] = doc["version"] + 1
        nodes_path.write_text(json.dumps(doc, ensure_ascii=False, sort_keys=True,
                                         indent=2) + "\n", encoding="utf-8")
        ver_report = pipeline.run(SAMPLES / "seed_42", tmp / "ver.db", resume=True)
        check("节点状态版本变化告警",
              "version_warning" in ver_report.get("resume_info", {}))
    finally:
        nodes_path.write_text(original, encoding="utf-8")

    failed = [name for name, ok, _ in CHECKS if not ok]
    print(f"\n共 {len(CHECKS)} 项检查，通过 {len(CHECKS) - len(failed)} 项")
    if failed:
        print("未通过:", *failed, sep="\n  - ")
        return 1
    print("全部验收通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
