#!/usr/bin/env python3
"""端到端验收脚本：核对题目验收口径的全部关键不变量。

用法：
    python verify.py

它会检查工作目录中由 `python run_pipeline.py all` 生成的正式产物，
并额外做一次同种子确定性复算、一次独立核算重跑与 unittest 套件。
任何一项不满足即打印 [FAIL] 并以退出码 1 结束。
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

CHECKS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    CHECKS.append((name, bool(ok), detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" -- {detail}" if detail and not ok else ""))


def load_json(rel: str):
    return json.loads((ROOT / rel).read_text(encoding="utf-8"))


def main() -> int:
    # 0. 运行环境
    try:
        import numpy  # noqa: F401
        import sqlite3

        check(
            "Python3 + NumPy + 标准库 sqlite3 可用",
            True,
            f"numpy={numpy.__version__}, sqlite={sqlite3.sqlite_version}",
        )
    except Exception as exc:  # pragma: no cover
        check("Python3 + NumPy + sqlite3 可用", False, repr(exc))
        return _finish()

    # 1. 数据库与查询清单可读
    from waterstat.db import check_database_readable

    try:
        db_info = check_database_readable(ROOT / "data" / "water_meters.db")
        check(
            "SQLite 数据库与 readings/query_specs/partition_registry 可读",
            db_info["reading_rows"] == 21600 and db_info["query_rows"] == 24,
            f"readings={db_info['reading_rows']}, queries={db_info['query_rows']}, "
            f"db_bytes={db_info['db_bytes']}",
        )
    except Exception as exc:
        check("SQLite 数据库可读", False, repr(exc))
        return _finish()

    # 2. 关键产物存在且可解析
    required = [
        "output/queries.json",
        "output/correlation_matrix.json",
        "output/column_pairs.json",
        "output/stats_objects_v1.json",
        "output/stats_objects.json",
        "output/estimates_v1.json",
        "output/reconciliation_v1.json",
        "output/deviation_list_v1.json",
        "output/rebuild_comparison.json",
        "output/estimates_final.json",
        "output/reconciliation_final.json",
        "output/audit_report.json",
        "output/run_summary.json",
        "output/pipeline_report.md",
        "snapshots/snapshot.json",
    ]
    missing = [rel for rel in required if not (ROOT / rel).exists()]
    check("全部快照/估算/对账/审计产物已生成", not missing, f"missing={missing}")
    if missing:
        return _finish()

    summary = load_json("output/run_summary.json")
    corr = load_json("output/correlation_matrix.json")
    rec1 = load_json("output/reconciliation_v1.json")
    rec2 = load_json("output/reconciliation_final.json")
    rebuild = load_json("output/rebuild_comparison.json")
    conv = rebuild["convergence"]
    audit = load_json("output/audit_report.json")
    snapshot = load_json("snapshots/snapshot.json")
    stats_final = load_json("output/stats_objects.json")["stats_objects"]
    stats_v1 = load_json("output/stats_objects_v1.json")["stats_objects"]

    # 3. 确定性：同种子/规模两次生成逐行相同
    from waterstat.config import GenConfig
    from waterstat.generator import generate_dataset

    ds_a = generate_dataset(GenConfig())
    ds_b = generate_dataset(GenConfig())
    check(
        "固定种子下记录与查询逐行可复现",
        ds_a.readings_sha256 == ds_b.readings_sha256 and ds_a.queries == ds_b.queries,
        f"sha256={ds_a.readings_sha256[:16]}",
    )
    check("正式产物使用固定整数种子 42", summary["generation"]["seed"] == 42)
    check(
        "正式 SQLite 产物由默认种子生成器产出（记录哈希一致）",
        summary["generation"].get("readings_sha256") == ds_a.readings_sha256,
        f"artifact={str(summary['generation'].get('readings_sha256'))[:16]} "
        f"fresh={ds_a.readings_sha256[:16]}",
    )

    # 4. 相关矩阵与强相关列对
    check(
        "相关矩阵为 5x5 且逐对标注方法",
        len(corr["matrix"]) == 5
        and all(len(row) == 5 for row in corr["matrix"])
        and bool(corr.get("method_policy")),
    )
    strong_ids = {p["pair_id"]: p for p in corr["strong_pairs"]}
    hb_corr = strong_ids.get("household_code__batch_no")
    check(
        "住户编码×抄表批次 Cramér's V 超过强相关阈值 0.6",
        hb_corr is not None and hb_corr["coefficient"] >= 0.6,
        f"V={hb_corr['coefficient'] if hb_corr else None}",
    )
    check(
        "列对清单按 |系数| 降序且含强相关标记",
        corr["pairs_ranked"] == sorted(
            corr["pairs_ranked"], key=lambda p: (-p["abs_coefficient"], p["pair_id"])
        )
        and all("strong" in p for p in corr["pairs_ranked"]),
    )

    # 5. 多列统计对象：联合频度/桶边界/每桶行数/预算合并/版本
    hb_v2 = next(o for o in stats_final if o["pair_id"] == "household_code__batch_no")
    hb_v1 = next(o for o in stats_v1 if o["pair_id"] == "household_code__batch_no")
    check(
        "v2 H×B 对象含联合频度、桶边界与每桶行数",
        bool(hb_v2["joint_freq"])
        and len(hb_v2["buckets"]) == 12
        and all("row_count" in b and "edge_lo" in b and "edge_hi" in b for b in hb_v2["buckets"]),
    )
    check(
        "v1 H×B 对象超预算触发可复现低频合并并标记近似桶",
        bool(hb_v1["approx_groups"])
        and hb_v1["memory"]["merged_cells"] > 0
        and hb_v1["memory"]["budget_satisfied"]
        and all(g.get("rule_id") for g in hb_v1["approx_groups"]),
        f"merged={hb_v1['memory']['merged_cells']}, groups={len(hb_v1['approx_groups'])}",
    )
    check(
        "快照整体替换识别 H×B 版本号 v1->v2",
        any(
            c["pair_id"] == "household_code__batch_no"
            and c["from_version"] == 1
            and c["to_version"] == 2
            for c in snapshot["snapshot_meta"]["version_changes_detected"]
        ),
    )
    check(
        "快照包含矩阵/v1+v2 统计对象/两阶段估计对账/偏差清单/重建对比/审计",
        all(
            key in snapshot
            for key in (
                "correlation", "stats_objects", "stats_objects_v1",
                "estimates_v1", "reconciliation_v1", "deviation_list_v1",
                "rebuild_comparison", "estimates_final", "reconciliation_final", "audit",
            )
        ),
    )
    leftovers = list((ROOT / "snapshots").glob(".*.tmp"))
    check("快照原子替换无临时文件残留", not leftovers, f"leftovers={leftovers}")

    # 6. 逐条扫描对账与生成器内嵌真值
    check(
        "生成器内嵌真实行数/分区与全表逐条扫描全部一致",
        rec1["all_embedded_truth_consistent"] and rec2["all_embedded_truth_consistent"],
    )
    check(
        "分区裁剪错位清单：v1 存在错位、重建后归零",
        rec1["summary"]["partition_mismatch_count"] > 0
        and rec2["summary"]["partition_mismatch_count"] == 0,
        f"v1={rec1['summary']['partition_mismatch_count']}, v2={rec2['summary']['partition_mismatch_count']}",
    )
    v1_over = set(rec1["over_threshold_ids"])
    v2_over = set(rec2["over_threshold_ids"])
    expected_first = next((qid for qid in rec1["over_threshold_ids"] if qid not in v2_over), None)
    check(
        "首个超限转未超限标识与逐查询对比/摘要一致",
        conv["first_recovered_query_id"] == expected_first
        == summary["convergence"]["first_recovered_query_id"],
        f"first={conv['first_recovered_query_id']}",
    )
    check(
        "仍超限查询数在对比、对账与摘要间一致",
        conv["still_over_count"] == len(v2_over)
        == summary["convergence"]["still_over_count"],
        f"still={sorted(v2_over)}",
    )
    check(
        "选择性重建仅升级受影响 H×B，其余列对保留 v1",
        any(r["pair_id"] == "household_code__batch_no" and r["version_after"] == 2
            for r in rebuild["rebuilt"])
        and {r["pair_id"]: r["version"] for r in rebuild["retained"]} == {
            "household_code__meter_id": 1,
            "meter_id__batch_no": 1,
        },
    )
    check(
        "重建后 H×B 联合选择率列对偏差全部收敛到 0",
        summary["pair_convergence"]["all_pair_selectivity_exact_after_rebuild"]
        and conv["max_pair_deviation_v2"] == 0.0
        and conv["max_pair_deviation_v1"] > 0,
        f"pair max dev v1={conv['max_pair_deviation_v1']} v2={conv['max_pair_deviation_v2']}",
    )
    check(
        "平均端到端相对偏差下降",
        rec2["summary"]["mean_relative_deviation"] < rec1["summary"]["mean_relative_deviation"],
        f"mean {rec1['summary']['mean_relative_deviation']} -> {rec2['summary']['mean_relative_deviation']}",
    )

    # 7. 独立核算：报告 + 重新独立复算
    check(
        "独立核算报告逐查询一致且无不一致项",
        audit["n_queries"] == 24
        and audit["matched_count"] == 24
        and audit["mismatch_count"] == 0
        and all(r["match"] for r in audit["results"]),
    )
    from waterstat.audit import run_audit

    with tempfile.TemporaryDirectory() as tmp:
        fresh_report = run_audit(
            stats_path=ROOT / "output" / "stats_objects.json",
            queries_path=ROOT / "output" / "queries.json",
            estimates_path=ROOT / "output" / "estimates_final.json",
            report_path=Path(tmp) / "audit_fresh.json",
            tol=1e-6,
        )
        check("独立核算实现可脱离报告重新复算 24 个查询", fresh_report["all_match"])

    # 8. 单元测试套件
    proc = subprocess.run(
        [sys.executable, "-m", "unittest", "discover", "-s", "tests"],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    check("unittest 测试套件全部通过", proc.returncode == 0, proc.stderr[-400:])

    return _finish()


def _finish() -> int:
    failed = [name for name, ok, _ in CHECKS if not ok]
    print("\n" + "=" * 64)
    print(f"验收检查 {len(CHECKS) - len(failed)}/{len(CHECKS)} 通过")
    if failed:
        print("VERIFY FAIL:")
        for name in failed:
            print(f"  - {name}")
        return 1
    print("VERIFY PASS: 生成对账 / 裁剪错位 / 重建收敛 / 独立核算 / 快照版本全部核对一致")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
