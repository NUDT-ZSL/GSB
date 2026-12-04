#!/usr/bin/env python3
"""端到端验收脚本（仅标准库）。

执行方式：
    python3 scripts/acceptance_check.py

它会：
1. 以子进程按顺序跑 generate/adjudicate/verify/reevaluate 四个 CLI 阶段；
2. 验证非法种子(exit 3)与非法索引声明(exit 4)被拒绝；
3. 验证同种子样本字节级复现、不同种子不同；
4. 以顺序扫描报告与 SQLite 诊断表为准，逐查询核对命中集合/排序/路径对应；
5. 复算代价构成算术，并在迟到后状态下用裁决器独立全量重算，与持久化 b8 裁决比对；
6. 独立圈定受影响查询，核对重估-全量一致与跨快照顺序稳定；
7. 验证 history 检索与 `run.py all` 一键入口。

全部通过写 reports/acceptance_summary.json 并以 0 退出；否则退出码 6。
"""

from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from glacier import storage  # noqa: E402
from glacier.adjudicator import adjudicate_query, choose_decision  # noqa: E402
from glacier.config import (  # noqa: E402
    DEFAULT_DATA_DIR,
    DEFAULT_INDEXES_PATH,
    DEFAULT_REPORT_DIR,
    load_index_declarations,
    read_json,
    write_json,
)
from glacier.cost import collect_stats  # noqa: E402
from glacier.predicates import parse_template, where_clause  # noqa: E402

SEED = "20240715"


class CheckList:
    def __init__(self) -> None:
        self.checks: list[dict] = []
        self.failures: list[str] = []

    def check(self, name: str, ok: bool, detail: str = "") -> bool:
        self.checks.append({"name": name, "ok": bool(ok), "detail": detail})
        if not ok:
            self.failures.append(f"{name}: {detail}")
        print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" -- {detail}" if detail and not ok else ""))
        return bool(ok)


def run_cli(*args: str, cwd: Path = ROOT) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(ROOT / "run.py"), *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        timeout=120,
    )


def write_temp_index(payload: str, tmp: Path, name: str = "bad_index.json") -> Path:
    path = tmp / name
    path.write_text(payload, encoding="utf-8")
    return path


def main() -> int:
    checks = CheckList()
    tmp_root = Path(tempfile.mkdtemp(prefix="gsb_accept_"))

    # ------------------------------------------------------------------
    # 0. 负面输入：非法种子 -> 3；非法索引声明 -> 4
    # ------------------------------------------------------------------
    for bad_seed in ("abc", "-3", "12.5", "99999999999999999999999"):
        proc = run_cli(
            "generate", "--seed", bad_seed, "--force",
            "--data-dir", str(tmp_root / f"seed_{bad_seed.replace('-', 'm')}"),
            "--report-dir", str(tmp_root / "seed_rep"),
        )
        checks.check(
            f"非法种子被拒绝 exit=3 ({bad_seed!r})",
            proc.returncode == 3 and "非法种子" in proc.stderr,
            f"rc={proc.returncode} stderr={proc.stderr.strip()[:160]}",
        )

    bad_index_cases = {
        "malformed.json": "{ not json",
        "unknown_col.json": json.dumps({"indexes": [{"name": "bad", "columns": ["nope"]}]}),
        "empty_cols.json": json.dumps({"indexes": [{"name": "bad", "columns": []}]}),
        "dup_col.json": json.dumps({"indexes": [{"name": "bad", "columns": ["station_code", "station_code"]}]}),
        "dup_name.json": json.dumps({"indexes": [
            {"name": "dup", "columns": ["station_code"]},
            {"name": "dup", "columns": ["obs_time"]}]}),
        "empty_list.json": json.dumps({"indexes": []}),
    }
    for filename, payload in bad_index_cases.items():
        index_path = write_temp_index(payload, tmp_root, filename)
        proc = run_cli(
            "adjudicate", "--indexes", str(index_path),
            "--data-dir", str(tmp_root / "no_db"),
            "--report-dir", str(tmp_root / "rep"),
        )
        checks.check(
            f"非法索引声明被拒绝 exit=4 ({filename})",
            proc.returncode == 4 and "拒绝执行" in proc.stderr,
            f"rc={proc.returncode} stderr={proc.stderr.strip()[:160]}",
        )

    # ------------------------------------------------------------------
    # 1. 同种子复现性（两个独立目录）+ 不同种子不同
    # ------------------------------------------------------------------
    repro_dirs = []
    for tag, seed in (("a", SEED), ("b", SEED), ("c", "20240716")):
        data_dir = tmp_root / f"repro_{tag}" / "data"
        rep_dir = tmp_root / f"repro_{tag}" / "rep"
        proc = run_cli("generate", "--seed", seed, "--force",
                       "--data-dir", str(data_dir), "--report-dir", str(rep_dir))
        checks.check(f"复现性生成 {tag} (seed={seed}) rc=0", proc.returncode == 0,
                     proc.stderr[-300:])
        repro_dirs.append(data_dir)
    manifest_a = (repro_dirs[0] / "sample_manifest.json").read_bytes()
    manifest_b = (repro_dirs[1] / "sample_manifest.json").read_bytes()
    manifest_c = (repro_dirs[2] / "sample_manifest.json").read_bytes()
    checks.check("同一种子样本字节级完全复现", manifest_a == manifest_b,
                 f"len={len(manifest_a)} vs {len(manifest_b)}")
    checks.check("不同种子产生不同样本", manifest_a != manifest_c)

    # ------------------------------------------------------------------
    # 2. 规范四阶段顺序执行（工作区默认目录）
    # ------------------------------------------------------------------
    for stage, args in (
        ("generate", ["generate", "--force", "--seed", SEED]),
        ("adjudicate", ["adjudicate"]),
        ("verify", ["verify"]),
        ("reevaluate", ["reevaluate"]),
    ):
        proc = run_cli(*args)
        checks.check(f"CLI 阶段 {stage} 退出码 0", proc.returncode == 0,
                     f"rc={proc.returncode}\nstdout_tail={proc.stdout[-400:]}\nstderr={proc.stderr[-400:]}")

    adj_report = read_json(DEFAULT_REPORT_DIR / "adjudication_initial.json")
    ver_report = read_json(DEFAULT_REPORT_DIR / "verification_initial.json")
    ree_report = read_json(DEFAULT_REPORT_DIR / "reevaluate.json")
    gen_summary = read_json(DEFAULT_REPORT_DIR / "generate_summary.json")

    conn = sqlite3.connect(str(DEFAULT_DATA_DIR / "glacier.db"))
    conn.row_factory = sqlite3.Row

    # ------------------------------------------------------------------
    # 3. 样本规模与结构
    # ------------------------------------------------------------------
    n_records = conn.execute("SELECT COUNT(*) c FROM obs_record").fetchone()["c"]
    n_initial = conn.execute(
        "SELECT COUNT(*) c FROM obs_record r JOIN arrival_batch b ON r.batch_no=b.batch_no "
        "WHERE b.phase='initial'"
    ).fetchone()["c"]
    n_late = conn.execute(
        "SELECT COUNT(*) c FROM obs_record r JOIN arrival_batch b ON r.batch_no=b.batch_no "
        "WHERE b.phase='late'"
    ).fetchone()["c"]
    n_batches = conn.execute("SELECT COUNT(*) c FROM arrival_batch").fetchone()["c"]
    checks.check("样本规模 7515 初始 + 300 迟到 + 8 批次",
                n_initial == 7515 and n_late == 300 and n_records == 7815 and n_batches == 8,
                f"initial={n_initial} late={n_late} total={n_records} batches={n_batches}")
    skew_rows = conn.execute(
        "SELECT station_code, COUNT(*) c FROM obs_record WHERE batch_no<=6 "
        "GROUP BY station_code ORDER BY c DESC"
    ).fetchall()
    top_share = skew_rows[0]["c"] / n_initial
    tail_count = sum(r["c"] for r in skew_rows[-2:])
    checks.check("站点密度明显偏斜（首站占比>35%，末两站<60 条）",
                 top_share > 0.35 and tail_count < 60,
                 f"top={skew_rows[0]['station_code']} share={top_share:.3f} tail2={tail_count}")
    checks.check("查询模板 14 条且全部含三类谓词",
                 gen_summary["query_template_count"] == 14
                 and len(adj_report["queries"]) == 14,
                 f"templates={gen_summary['query_template_count']}")

    # ------------------------------------------------------------------
    # 4. 覆盖判定分支与退化裁决
    # ------------------------------------------------------------------
    by_q = {q["query_id"]: q for q in adj_report["queries"]}
    expected_guard = {
        "Q03-PREFIX01-SEASON-ICE": "degenerate_full_time_range",
        "Q04-EMPTY-PREFIX-NARROW": "degenerate_empty_station_prefix",
        "Q05-S001-YEAR-ICE": "degenerate_full_time_range",
    }
    for qid, reason in expected_guard.items():
        q = by_q[qid]
        dec = q["decision"]
        checks.check(
            f"退化查询 {qid} 走顺序扫描（{reason}）",
            dec["chosen_path_id"] == "SEQSCAN"
            and dec["degenerate_guard"] is True
            and dec["degenerate_reason"] == reason,
            f"chosen={dec['chosen_path_id']} reason={dec['degenerate_reason']}",
        )

    for qid, q in by_q.items():
        dec = q["decision"]
        if qid in expected_guard:
            continue
        chosen_cov = next(
            c for c in q["coverage"]["indexes"] if c["index_name"] == dec["chosen_path_id"]
        )
        checks.check(
            f"非退化查询 {qid} 选定索引且首列前缀确被覆盖",
            dec["path_kind"] == "composite_index"
            and chosen_cov["eligible_for_seek"] is True
            and chosen_cov["leading_covered"] is True,
            f"chosen={dec['chosen_path_id']} eligible={chosen_cov['eligible_for_seek']}",
        )

    all_roles = {
        role
        for q in adj_report["queries"]
        for cov in q["coverage"]["indexes"]
        for col in cov["column_reports"]
        for role in [col["seek_role"]]
    }
    required_roles = {
        "leading_prefix_range",
        "leading_prefix_collapsed_equality",
        "leading_equality_seek",
        "range_terminator",
        "range_terminator_prefix",
        "residual_index_filter",
        "leading_uncovered",
        "unpredicated_column",
    }
    missing_roles = required_roles - all_roles
    checks.check("覆盖判定分支齐全（前缀范围/折叠等值/等值/范围终止/残余过滤/首列未覆盖/无谓词列）",
                 not missing_roles, f"missing={sorted(missing_roles)} roles={sorted(all_roles)}")

    q04 = by_q["Q04-EMPTY-PREFIX-NARROW"]
    station_lead_uncovered = [
        cov["index_name"] for cov in q04["coverage"]["indexes"]
        if cov["leading_column"] == "station_code" and not cov["leading_covered"]
    ]
    checks.check("空前缀下所有站点首列索引判定首列未覆盖",
                 set(station_lead_uncovered) == {
                     "idx_station_time_element", "idx_station_element_time",
                     "idx_station_time", "idx_cover_profile"},
                 str(station_lead_uncovered))

    q01 = by_q["Q01-S001-JULY-ICE"]
    cov_ste = next(c for c in q01["coverage"]["indexes"]
                   if c["index_name"] == "idx_station_element_time")
    roles_ste = {c["column"]: c["seek_role"] for c in cov_ste["column_reports"]}
    checks.check("单站前缀折叠为等值且 element/time 形成完整 seek 前缀",
                 roles_ste.get("station_code") == "leading_prefix_collapsed_equality"
                 and roles_ste.get("element") == "equality_seek"
                 and roles_ste.get("obs_time") == "range_terminator"
                 and cov_ste["seek_columns"] == ["station_code", "element", "obs_time"],
                 json.dumps(roles_ste, ensure_ascii=False))

    # 裁决结果必须等于用报告内代价重跑选择函数的结果（唯一裁决可复算）。
    reselection_bad = []
    for q in adj_report["queries"]:
        rebuilt = choose_decision(q["degenerate_reason"], q["costs"]["seqscan"], q["costs"]["indexes"])
        if rebuilt["chosen_path_id"] != q["decision"]["chosen_path_id"]:
            reselection_bad.append(q["query_id"])
    checks.check("报告裁决可由代价构成重新选择且结果唯一一致", not reselection_bad,
                 f"mismatch={reselection_bad}")

    # ------------------------------------------------------------------
    # 5. 代价构成算术可复算
    # ------------------------------------------------------------------
    arith_bad = []
    for q in adj_report["queries"]:
        for cost in [q["costs"]["seqscan"], *q["costs"]["indexes"]]:
            comp = cost["components"]
            weights = cost["weights"]
            if cost["path_id"] == "SEQSCAN":
                key_ok = comp["key_comparisons"] == comp["predicate_comparisons"] + comp["sort_comparisons"]
                total_calc = (
                    comp["key_comparisons"] * weights["key_cmp"]
                    + comp["table_page_reads"] * weights["seq_table_page"]
                )
            else:
                key_ok = (
                    comp["key_comparisons"]
                    == comp["descent_comparisons"]
                    + comp["index_predicate_comparisons"]
                    + comp["table_predicate_comparisons"]
                    + comp["sort_comparisons"]
                )
                total_calc = (
                    comp["key_comparisons"] * weights["key_cmp"]
                    + comp["index_page_reads"] * weights["index_page"]
                    + comp["table_page_reads"] * cost["page_weight_used"]
                )
            if not key_ok or total_calc != cost["total_cost"]:
                arith_bad.append((q["query_id"], cost["path_id"], key_ok, total_calc, cost["total_cost"]))
    checks.check("全部代价构成算术自洽且 total_cost 可复算", not arith_bad, str(arith_bad[:3]))

    # ------------------------------------------------------------------
    # 6. 顺序扫描基准核对（初始快照报告 + DB）
    # ------------------------------------------------------------------
    checks.check("初始核对报告 all_matched=True", ver_report["all_matched"] is True
                 and ver_report["failure_count"] == 0,
                 f"failure_count={ver_report['failure_count']}")
    verify_bad = [
        r["query_id"] for r in ver_report["results"]
        if not r["fully_verified"] or r["missing_count"] or r["extra_count"]
        or r["order_mismatch_count"]
    ]
    checks.check("14 条查询命中集合/排序键/路径对应全部通过且差异清单为空",
                 len(ver_report["results"]) == 14 and not verify_bad, str(verify_bad))
    db_ver_b6 = conn.execute(
        "SELECT COUNT(*) c, SUM(matched) m FROM verification_run WHERE snapshot_batch_no=6"
    ).fetchone()
    checks.check("诊断表 verification_run B06 14 条全部 matched",
                 db_ver_b6["c"] == 14 and db_ver_b6["m"] == 14,
                 f"rows={db_ver_b6['c']} matched={db_ver_b6['m']}")

    # ------------------------------------------------------------------
    # 7. 迟到批次受影响圈定 + 重估 vs 全量重算（独立 live 重算 B08）
    # ------------------------------------------------------------------
    templates = read_json(DEFAULT_DATA_DIR / "query_templates.json")
    decls = load_index_declarations(DEFAULT_INDEXES_PATH)
    stats_now = collect_stats(conn)
    live_b8: dict[str, dict] = {}
    live_compare_bad = []
    for template in templates:
        pkg = adjudicate_query(conn, template, decls, stats=stats_now, snapshot_batch_no=8)
        live_b8[template["query_id"]] = pkg
        row = conn.execute(
            "SELECT decision_json, total_cost FROM adj_run WHERE query_id=? AND snapshot_batch_no=8 "
            "ORDER BY run_id DESC LIMIT 1",
            (template["query_id"],),
        ).fetchone()
        persisted_decision = json.loads(row["decision_json"])
        if (
            persisted_decision["chosen_path_id"] != pkg["decision"]["chosen_path_id"]
            or int(row["total_cost"]) != pkg["decision"]["chosen_total_cost"]
        ):
            live_compare_bad.append(template["query_id"])
    checks.check("B08 独立全量重算与持久化重估裁决逐查询路径/代价一致",
                 not live_compare_bad, str(live_compare_bad))

    expected_affected = set()
    for template in templates:
        conditions, params = where_clause(parse_template(template))
        added = storage.count_late_matching(conn, conditions, params)
        if added > 0:
            expected_affected.add(template["query_id"])
    report_affected = set(ree_report["affected_query_ids"])
    checks.check("受影响查询圈定与迟到记录谓词交集独立计算一致",
                 report_affected == expected_affected
                 and {"Q09-S001-JUN-ICE-LATE", "Q10-S002-JUN-ICE-LATE"} <= report_affected,
                 f"report={sorted(report_affected)} independent={sorted(expected_affected)}")
    checks.check("重估报告声明增量=全量一致且跨快照顺序稳定",
                 ree_report["all_incremental_match_full_recompute"] is True
                 and ree_report["all_order_stable"] is True
                 and ree_report["post_late_verification_all_matched"] is True)
    reeval_rows = conn.execute("SELECT * FROM reeval_compare").fetchall()
    checks.check("reeval_compare 14 行且 consistent/order_stable 全为 1",
                 len(reeval_rows) == 14
                 and all(r["consistent"] == 1 and r["order_stable"] == 1 for r in reeval_rows),
                 f"rows={len(reeval_rows)}")

    # 独立验证跨快照相对顺序：B08 键序列剔除迟到 record_id 后必须等于 B06 键序列。
    late_ids = storage.late_record_ids(conn)
    stability_bad = []
    for template in templates:
        qid = template["query_id"]
        snap6 = storage.get_hit_snapshot(conn, qid, 6)
        snap8 = storage.get_hit_snapshot(conn, qid, 8)
        keys6 = json.loads(snap6["ordered_keys_json"])
        keys8 = json.loads(snap8["ordered_keys_json"])
        filtered = [key for key in keys8 if int(key[1]) not in late_ids]
        if filtered != keys6:
            stability_bad.append(qid)
    checks.check("跨快照顺序不变性：剔除新增迟到记录后键序列与 B06 完全相同",
                 not stability_bad, str(stability_bad))

    # 诊断表跨批次追加与按查询+批次检索。
    hist_proc = run_cli("history", "--query", "Q09-S001-JUN-ICE-LATE", "--json")
    hist_rows = json.loads(hist_proc.stdout) if hist_proc.returncode == 0 else []
    batches_in_history = {row["snapshot_batch_no"] for row in hist_rows}
    checks.check("history --query --json 可检索 Q09 的 B06/B08 两批裁决",
                 hist_proc.returncode == 0 and batches_in_history == {6, 8},
                 f"rc={hist_proc.returncode} batches={batches_in_history}")
    hist_text = run_cli("history", "--query", "Q09-S001-JUN-ICE-LATE")
    checks.check("history 文本表输出 rc=0 且含两个批次",
                 hist_text.returncode == 0 and "B06" in hist_text.stdout and "B08" in hist_text.stdout,
                 hist_text.stderr[-200:])
    adj_count = conn.execute("SELECT COUNT(*) c FROM adj_run").fetchone()["c"]
    checks.check("adj_run 跨批次追加 28 行（14 查询 x 2 快照）", adj_count == 28, f"count={adj_count}")

    conn.close()

    # ------------------------------------------------------------------
    # 8. 一键入口 `run.py all --force` 最终冒烟（同时把工作区产物刷新为最终代码）
    # ------------------------------------------------------------------
    smoke = run_cli("all", "--force", "--seed", SEED)
    checks.check("`run.py all --force` 一键四阶段退出码 0", smoke.returncode == 0,
                 f"rc={smoke.returncode}\n{smoke.stdout[-800:]}\n{smoke.stderr[-400:]}")
    if smoke.returncode == 0:
        final_ver = read_json(DEFAULT_REPORT_DIR / "verification_initial.json")
        final_ree = read_json(DEFAULT_REPORT_DIR / "reevaluate.json")
        checks.check("一键流程产物核对全通过",
                     final_ver["all_matched"] is True
                     and final_ree["all_incremental_match_full_recompute"] is True
                     and final_ree["all_order_stable"] is True)

    summary = {
        "script": "scripts/acceptance_check.py",
        "seed": SEED,
        "total_checks": len(checks.checks),
        "passed": sum(1 for c in checks.checks if c["ok"]),
        "failed": len(checks.failures),
        "failures": checks.failures,
        "checks": checks.checks,
    }
    write_json(DEFAULT_REPORT_DIR / "acceptance_summary.json", summary)
    print("\n" + "=" * 78)
    if checks.failures:
        print(f"ACCEPTANCE FAIL: {len(checks.failures)}/{len(checks.checks)} 项失败")
        for failure in checks.failures:
            print("  -", failure)
        print(f"摘要：{DEFAULT_REPORT_DIR / 'acceptance_summary.json'}")
        return 6
    print(f"ACCEPTANCE PASS: 全部 {len(checks.checks)} 项检查通过")
    print(f"摘要：{DEFAULT_REPORT_DIR / 'acceptance_summary.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
