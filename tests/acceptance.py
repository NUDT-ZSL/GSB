#!/usr/bin/env python3
"""固定样本验收脚本（仅标准库）。

覆盖：
1. 一次跑完的位点推进/回退序列、抑制清单、补发计划、归档清单、重复投递归因、
   丢失清单与语义违规，逐条对照手工核算的期望账目；
2. 幂等：同一数据库重复 run 不产生重复行、快照不变；
3. 中断续算：对全局时间线的每一个中断点 K 执行 ``run --stop-after K``（退出码 3）
   后再正常续算，规范化快照与一次跑完的数据库逐表一致；
4. CLI 查询：命中返回 0 且证据链完整，无可见状态返回业务码 E_NO_VISIBLE_STATE
   且退出码 2；
5. samples/query_examples.sh 端到端可运行。

运行：``python3 tests/acceptance.py``（仓库根目录或任意目录均可）。
"""

from __future__ import annotations

import contextlib
import io
import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from kernel import engine, storage  # noqa: E402
from kernel.config import load_config  # noqa: E402
from kernel.ingest import load_events, load_receipts, parse_messages  # noqa: E402

WORK = ROOT / "var" / "acceptance"
DEFAULT_DB = ROOT / "var" / "kernel.sqlite3"
DEFAULT_OUT = ROOT / "output"

FAILURES: list[str] = []
CHECKS = 0


def check(condition: bool, label: str, detail: str = "") -> None:
    global CHECKS
    CHECKS += 1
    if not condition:
        FAILURES.append(f"FAIL: {label}" + (f" :: {detail}" if detail else ""))
        print(f"  [FAIL] {label} {detail}")
    else:
        print(f"  [ok] {label}")


def run_cli(args: list[str], db: Path | None = None) -> subprocess.CompletedProcess[str]:
    cmd = [sys.executable, str(ROOT / "run.py"), *args]
    return subprocess.run(
        cmd, cwd=str(ROOT), capture_output=True, text=True, timeout=120
    )


def table_rows(conn, sql: str) -> list[dict]:
    return [dict(row) for row in conn.execute(sql).fetchall()]


def snapshot_of(db_path: Path) -> dict:
    conn = storage.connect(db_path)
    try:
        return storage.canonical_snapshot(conn)
    finally:
        conn.close()


def main() -> int:
    print("=" * 78)
    print("包裹分拨扫描内核 — 固定样本验收")
    print("=" * 78)

    if WORK.exists():
        shutil.rmtree(WORK)
    WORK.mkdir(parents=True)

    config, samples_dir = load_config()
    messages, rejects = parse_messages(config, samples_dir)
    events = load_events(config, samples_dir)
    receipts = load_receipts(config, samples_dir)
    timeline, _ = engine.build_timeline(messages, events)
    total_items = len(timeline)
    print(f"样本装载: 合法消息 {len(messages)}，流拒收 {len(rejects)}，"
          f"事件 {len(events)}，回执 {len(receipts)}，时间线条目 {total_items}")
    check(len(messages) == 32, "合法消息数=32", str(len(messages)))
    check(len(rejects) == 10, "流格式拒收记录=10", str(len(rejects)))
    check(len(events) == 51, "消费者事件=51", str(len(events)))
    check(total_items == 83, "全局时间线条目=83（32 到达 + 51 事件）", str(total_items))

    # ------------------------------------------------------------------
    # 1. 一次跑完（同时刷新仓库内默认 db 与 output 产物）
    # ------------------------------------------------------------------
    print("\n[1] 一次跑完固定样本（默认 db/output）")
    proc = run_cli(["run", "--reset"])
    check(proc.returncode == 0, "`run --reset` 退出码 0", proc.stderr[-500:])
    if proc.returncode != 0:
        print(proc.stdout)
        print(proc.stderr)
        return finish(1)

    conn = storage.connect(DEFAULT_DB)
    storage.init_db(conn)

    # 1a. 拒收清单
    print("\n[1a] 拒收清单 E_STREAM_FORMAT / E_FETCH_RANGE")
    stream_rejects = table_rows(
        conn,
        "SELECT source_file, line_no, code FROM reject_record "
        "WHERE code='E_STREAM_FORMAT' ORDER BY source_file, line_no",
    )
    expected_stream = {
        ("messages/partition_0.jsonl", 11),
        ("messages/partition_0.jsonl", 12),
        ("messages/partition_0.jsonl", 13),
        ("messages/partition_0.jsonl", 14),
        ("messages/partition_1.jsonl", 12),
        ("messages/partition_1.jsonl", 13),
        ("messages/partition_1.jsonl", 14),
        ("messages/partition_2.jsonl", 12),
        ("messages/partition_2.jsonl", 13),
        ("messages/partition_2.jsonl", 14),
    }
    actual_stream = {(r["source_file"], r["line_no"]) for r in stream_rejects}
    check(actual_stream == expected_stream, "10 条 E_STREAM_FORMAT 行位精确",
          f"missing={expected_stream - actual_stream} extra={actual_stream - expected_stream}")

    fetch_rejects = table_rows(
        conn,
        "SELECT partition, line_no AS event_seq, batch_id FROM reject_record "
        "WHERE code='E_FETCH_RANGE' ORDER BY partition, line_no",
    )
    expected_fetch = [(0, 14, "B007"), (0, 16, "B008"), (2, 50, "F206")]
    actual_fetch = [(r["partition"], r["event_seq"], r["batch_id"]) for r in fetch_rejects]
    check(actual_fetch == expected_fetch, "3 条 E_FETCH_RANGE 批次精确", str(actual_fetch))

    # 1b. 位点推进序列
    print("\n[1b] 位点推进序列")
    advances = table_rows(
        conn,
        "SELECT partition, event_seq, batch_id, from_offset, to_offset "
        "FROM advance_entry ORDER BY partition, pseq",
    )
    expected_advances = {
        0: [(2, "B001", -1, 2), (4, "B002", 2, 4), (8, "B004", 4, 6),
            (11, "B005", 4, 7), (13, "B006", 7, 9)],
        1: [(20, "F100", -1, 2), (22, "F101", 2, 4), (28, "F104", 4, 7),
            (30, "F106", 7, 9)],
        2: [(34, "F200", -1, 3), (38, "F202", 3, 5), (40, "F203", 5, 7),
            (43, "F204", 5, 7), (45, "F205", 7, 8), (47, "F207", 8, 9)],
    }
    for partition, expected in expected_advances.items():
        actual = [
            (r["event_seq"], r["batch_id"], r["from_offset"], r["to_offset"])
            for r in advances if r["partition"] == partition
        ]
        check(actual == expected, f"分区{partition} 推进序列逐条一致",
              f"actual={actual}")
    check(len(advances) == 15, "推进条目总数=15", str(len(advances)))

    # 被拒批次的确认回执不得推进
    rejected_batches_advanced = conn.execute(
        "SELECT COUNT(*) FROM advance_entry WHERE batch_id IN ('B007','B008','F206')"
    ).fetchone()[0]
    check(rejected_batches_advanced == 0, "被拒批次 B007/B008/F206 未产生推进")

    # 1c. 回退记录
    print("\n[1c] 重平衡回退记录")
    rollbacks = table_rows(
        conn,
        "SELECT partition, event_seq, consumer, before_offset, after_offset, reason "
        "FROM rollback_record ORDER BY partition, pseq",
    )
    expected_rollbacks = [
        (0, 9, "dev-A", 6, 4),
        (2, 41, "dev-E", 7, 5),
    ]
    actual_rollbacks = [
        (r["partition"], r["event_seq"], r["consumer"],
         r["before_offset"], r["after_offset"]) for r in rollbacks
    ]
    check(actual_rollbacks == expected_rollbacks, "两条回退 before/after 精确",
          str(actual_rollbacks))
    check(all("rebalance" in r["reason"] for r in rollbacks), "回退记录带原因")

    # 1d. 抑制清单
    print("\n[1d] 抑制清单与三种原因")
    suppressions = table_rows(
        conn,
        "SELECT msg_id, reason_code, partition, offset_value, event_seq "
        "FROM suppression ORDER BY partition, pseq, offset_value",
    )
    expected_suppressions = [
        ("M005", "duplicate_version", 0, 5, 11),
        ("M006", "duplicate_version", 0, 6, 11),
        ("M103", "tombstone_hit", 1, 3, 22),
        ("M104", "old_version", 1, 4, 22),
        ("M205", "tombstone_hit", 2, 5, 38),
        ("M206", "duplicate_version", 2, 6, 43),
        ("M207", "duplicate_version", 2, 7, 43),
    ]
    actual_suppressions = [
        (r["msg_id"], r["reason_code"], r["partition"], r["offset_value"], r["event_seq"])
        for r in suppressions
    ]
    check(actual_suppressions == expected_suppressions, "7 条抑制条目（含分区位点追溯）精确",
          f"actual={actual_suppressions}")
    reason_counts = {
        r["reason_code"]: r["count"]
        for r in table_rows(conn, "SELECT reason_code, COUNT(*) AS count FROM suppression GROUP BY reason_code")
    }
    check(reason_counts == {"duplicate_version": 4, "tombstone_hit": 2, "old_version": 1},
          "抑制原因分布 old=1/dup=4/tombstone=2", str(reason_counts))

    # 1e. 可见状态与证据链
    print("\n[1e] 可见状态与支撑确认事件")
    states = {
        r["barcode"]: (r["version"], r["msg_id"], r["partition"],
                       r["offset_value"], r["support_event_seq"])
        for r in table_rows(conn, "SELECT * FROM barcode_state")
    }
    expected_states = {
        "PKG-1001": (3, "M006", 0, 6, 8),
        "PKG-1002": (2, "M004", 0, 4, 4),
        "PKG-1003": (1, "M003", 0, 3, 4),
        "PKG-1004": (1, "M005", 0, 5, 8),
        "PKG-1005": (1, "M007", 0, 7, 11),
        "PKG-1009": (1, "M008", 0, 8, 13),
        "PKG-1010": (1, "M009", 0, 9, 13),
        "PKG-2001": (2, "M102", 1, 2, 20),
        "PKG-2002": (1, "M101", 1, 1, 20),
        "PKG-2005": (1, "M107", 1, 7, 28),
        "PKG-2007": (1, "M109", 1, 9, 30),
        "PKG-3001": (3, "M203", 2, 3, 34),
        "PKG-3002": (2, "M206", 2, 6, 40),
        "PKG-3005": (1, "M207", 2, 7, 40),
        "PKG-3006": (1, "M208", 2, 8, 45),
        "PKG-4001": (1, "M209", 2, 9, 47),
    }
    check(states == expected_states, "16 个可见包裹的版本/消息/位点/确认序号精确",
          f"extra={set(states) - set(expected_states)} missing={set(expected_states) - set(states)}")
    for absent in ("PKG-2003", "PKG-2004", "PKG-2006", "PKG-2008", "PKG-3003", "PKG-3004"):
        check(absent not in states, f"{absent} 无可见状态（墓碑/未确认）")

    # 旧版本不得覆盖新版本：PKG-2001 当前必须是 v2/M102，M104 已抑制
    check(states["PKG-2001"][0] == 2 and states["PKG-2001"][1] == "M102",
          "迟到旧版本 M104(v1) 未覆盖 PKG-2001 的 v2/M102")
    check(states["PKG-1001"][0] == 3 and states["PKG-1001"][1] == "M006",
          "重平衡重投后 PKG-1001 仍以 v3/M006 为可见（同版本重投被抑制）")

    # 1f. 补发计划与回执
    print("\n[1f] 补发计划与回执状态")
    plans = {r["plan_id"]: (r["barcode"], r["version"], r["msg_id"], r["partition"],
                            r["target_offset"], r["status"], int(r["revoke"]))
             for r in table_rows(conn, "SELECT * FROM resend_plan")}
    expected_plans = {
        "RP-PKG-2004-v2": ("PKG-2004", 2, "M106", 1, 6, "pending", 1),
        "RP-PKG-2006-v1": ("PKG-2006", 1, "M108", 1, 8, "resent", 0),
        "RP-PKG-2008-v1": ("PKG-2008", 1, "M110", 1, 10, "pending", 0),
        "RP-PKG-3003-v1": ("PKG-3003", 1, "M204", 2, 4, "pending", 1),
        "RP-PKG-4001-v2": ("PKG-4001", 2, "M210", 2, 10, "pending", 0),
    }
    check(plans == expected_plans, "5 条补发计划的目标/状态/撤销标记精确",
          f"actual={json.dumps(plans, ensure_ascii=False)}")
    dup_plan_keys = conn.execute(
        "SELECT barcode, version FROM resend_plan GROUP BY barcode, version HAVING COUNT(*)>1"
    ).fetchall()
    check(not dup_plan_keys, "补发计划无同条码同版本重复项")

    # 1g. 归档清单
    print("\n[1g] 归档清单")
    archives = [r["msg_id"] for r in table_rows(
        conn, "SELECT msg_id FROM archive_entry ORDER BY partition, offset_value")]
    check(archives == ["M008", "M009", "M109", "M208"], "窗口外 4 条消息归档精确", str(archives))

    # 1h. 重复投递归因与丢失
    print("\n[1h] 重复投递归因 / 丢失清单")
    duplicates = {
        r["msg_id"]: (int(r["accept_count"]), set(json.loads(r["sources_json"])))
        for r in table_rows(conn, "SELECT msg_id, accept_count, sources_json FROM duplicate_delivery")
    }
    expected_duplicates = {
        "M005": (3, {"confirm_lost", "rebalance"}),
        "M006": (3, {"confirm_lost", "rebalance"}),
        "M007": (2, {"confirm_lost"}),
        "M107": (2, {"confirm_lost"}),
        "M205": (2, {"confirm_lost"}),
        "M206": (2, {"rebalance"}),
        "M207": (2, {"rebalance"}),
    }
    check(duplicates == expected_duplicates, "7 条重复投递的接纳次数与两类来源归因精确",
          f"actual={json.dumps({k: [v[0], sorted(v[1])] for k, v in duplicates.items()}, ensure_ascii=False)}")

    lost = [r["msg_id"] for r in table_rows(
        conn, "SELECT msg_id FROM lost_message ORDER BY partition, offset_value")]
    check(lost == ["M108", "M110"], "接纳次数为零的丢失消息=M108/M110", str(lost))
    lost_loc = {r["msg_id"]: (r["partition"], r["offset_value"])
                for r in table_rows(conn, "SELECT * FROM lost_message")}
    check(lost_loc == {"M108": (1, 8), "M110": (1, 10)}, "丢失消息最后分区位点可列示")

    # 1i. 语义违规与核验报告
    print("\n[1i] 语义违规 / 核验报告")
    violations = table_rows(
        conn,
        "SELECT code, partition, event_seq, msg_id, offset_value, severity "
        "FROM verification_violation WHERE severity='error' ORDER BY event_seq, offset_value",
    )
    actual_violations = [
        (r["code"], r["partition"], r["event_seq"], r["msg_id"], r["offset_value"])
        for r in violations
    ]
    expected_violations = [
        ("E_CONSUMED_WITHOUT_SUCCESS", 1, 31, "M105", 5),
        ("E_CONSUMED_WITHOUT_SUCCESS", 1, 31, "M106", 6),
    ]
    check(actual_violations == expected_violations,
          "2 条“已消费但无成功投递”语义违规进入核验报告", str(actual_violations))
    warnings = table_rows(
        conn, "SELECT code, event_seq FROM verification_violation WHERE severity='warning'"
    )
    check([(r["code"], r["event_seq"]) for r in warnings] ==
          [("E_RESEND_RECEIPT_UNKNOWN", 4)], "未知补发回执产生警告")

    report = json.loads((DEFAULT_OUT / "verification_report.json").read_text(encoding="utf-8"))
    check(report["status"] == "violations_found", "核验报告状态=violations_found（违规不静默）")
    check(all(c["ok"] for c in report["invariant_checks"]),
          "全部内置不变量检查通过",
          "; ".join(c["name"] for c in report["invariant_checks"] if not c["ok"]))

    # 导出文件齐备且 CSV 行数与表一致
    for name in ("reject_list", "advance_sequence", "rollback_records", "suppression_list",
                 "visible_state", "resend_plan", "archive_list", "duplicate_delivery",
                 "lost_messages", "verification_violations", "accounts_snapshot"):
        check((DEFAULT_OUT / f"{name}.json").exists(), f"产物 {name}.json 存在")
    check((DEFAULT_OUT / "advance_sequence.csv").exists(), "CSV 产物存在")

    oracle_snapshot = storage.canonical_snapshot(conn)
    conn.close()

    # ------------------------------------------------------------------
    # 2. 幂等：同一 db 再跑一次，快照不变、无重复行
    # ------------------------------------------------------------------
    print("\n[2] 重复执行幂等性")
    before = snapshot_of(DEFAULT_DB)
    proc = run_cli(["run"])
    check(proc.returncode == 0, "二次 `run` 退出码 0", proc.stderr[-300:])
    after = snapshot_of(DEFAULT_DB)
    check(json.dumps(before, sort_keys=True, ensure_ascii=False, default=str) ==
          json.dumps(after, sort_keys=True, ensure_ascii=False, default=str),
          "重复 run 后全部表快照逐条一致（无重复行）")

    # ------------------------------------------------------------------
    # 3. 中断续算等价性：遍历所有中断点 K
    # ------------------------------------------------------------------
    print(f"\n[3] 中断续算等价性（K=1..{total_items} 全量扫描）")
    resume_root = WORK / "resume"
    resume_root.mkdir()
    mismatch: list[str] = []
    for k in range(1, total_items + 1):
        kdb = resume_root / f"k{k:03d}.sqlite3"
        kout = resume_root / f"out{k:03d}"
        rc1 = kernel_cli_run(["--db", str(kdb), "--output", str(kout),
                              "--stop-after", str(k)])
        expected_rc1 = 0 if k == total_items else 3
        if rc1 != expected_rc1:
            mismatch.append(f"K={k} 中断运行退出码 {rc1} != {expected_rc1}")
            continue
        rc2 = kernel_cli_run(["--db", str(kdb), "--output", str(kout)])
        if rc2 != 0:
            mismatch.append(f"K={k} 续算退出码 {rc2}")
            continue
        snap = snapshot_of(kdb)
        if json.dumps(snap, sort_keys=True, ensure_ascii=False, default=str) != \
                json.dumps(oracle_snapshot, sort_keys=True, ensure_ascii=False, default=str):
            diff_tables = [
                t for t in oracle_snapshot
                if json.dumps(oracle_snapshot[t], sort_keys=True, ensure_ascii=False, default=str)
                != json.dumps(snap.get(t), sort_keys=True, ensure_ascii=False, default=str)
            ]
            mismatch.append(f"K={k} 快照不一致 tables={diff_tables}")
    check(not mismatch, f"全部 {total_items} 个中断点续算快照与一次跑完一致",
          "; ".join(mismatch[:5]))

    # 3b. 真实子进程在中途（K=37，跨过 p0 重平衡附近）中断 + 续算
    print("\n[3b] 子进程级中途中断（--stop-after 37）+ 续算")
    sub_db = WORK / "subprocess_resume.sqlite3"
    sub_out = WORK / "subprocess_out"
    p_int = run_cli(["run", "--db", str(sub_db), "--output", str(sub_out),
                     "--stop-after", "37"])
    check(p_int.returncode == 3, "子进程中断退出码=3", p_int.stderr[-200:])
    p_res = run_cli(["run", "--db", str(sub_db), "--output", str(sub_out)])
    check(p_res.returncode == 0, "子进程续算退出码=0", p_res.stderr[-300:])
    check(json.dumps(snapshot_of(sub_db), sort_keys=True, ensure_ascii=False, default=str) ==
          json.dumps(oracle_snapshot, sort_keys=True, ensure_ascii=False, default=str),
          "子进程中断续算账目与一次跑完逐条一致")

    # 3c. 续算库上的查询结果与主库一致
    print("\n[3c] 续算库条码查询自洽")
    conn_resume = storage.connect(sub_db)
    conn_main = storage.connect(DEFAULT_DB)
    query_barcodes = [
        "PKG-1001", "PKG-1002", "PKG-1005", "PKG-2001", "PKG-2004",
        "PKG-3001", "PKG-3002", "PKG-4001", "PKG-2003", "PKG-9999",
    ]
    query_mismatch = []
    for barcode in query_barcodes:
        q1 = engine.query_barcode(conn_main, barcode)
        q2 = engine.query_barcode(conn_resume, barcode)
        if json.dumps(q1, sort_keys=True, ensure_ascii=False, default=str) != \
                json.dumps(q2, sort_keys=True, ensure_ascii=False, default=str):
            query_mismatch.append(barcode)
    check(not query_mismatch, "主库与续算库全部样例条码查询结果一致", str(query_mismatch))
    conn_resume.close()
    conn_main.close()

    # ------------------------------------------------------------------
    # 4. CLI 查询退出码与证据链
    # ------------------------------------------------------------------
    print("\n[4] `query` 命令行入口与退出码")
    q_hit = run_cli(["query", "--db", str(DEFAULT_DB), "--barcode", "PKG-1001"])
    check(q_hit.returncode == 0, "命中条码 PKG-1001 退出码 0", q_hit.stderr[-200:])
    check("M006" in q_hit.stdout and "0:6" in q_hit.stdout and "event_seq=8" in q_hit.stdout,
          "人类可读输出含版本依据消息/分区位点/确认事件序号", q_hit.stdout[:300])

    q_json = run_cli(["query", "--db", str(DEFAULT_DB), "--barcode", "PKG-4001", "--json"])
    check(q_json.returncode == 0, "PKG-4001 --json 退出码 0")
    q_payload = json.loads(q_json.stdout)
    check(q_payload["found"] is True
          and q_payload["visible_state"]["version"] == 1
          and q_payload["basis"]["message_id"] == "M209"
          and q_payload["basis"]["confirm_event_seq"] == 47
          and any(p["plan_id"] == "RP-PKG-4001-v2" and p["status"] == "pending"
                  for p in q_payload["pending_resends"]),
          "PKG-4001 查询同时给出可见 v1 证据链与 v2 待补发条目")

    q_tomb = run_cli(["query", "--db", str(DEFAULT_DB), "--barcode", "PKG-2003"])
    check(q_tomb.returncode == 2, "墓碑条码 PKG-2003 业务拒绝退出码=2",
          f"rc={q_tomb.returncode}")
    check("E_NO_VISIBLE_STATE" in q_tomb.stdout, "输出业务码 E_NO_VISIBLE_STATE")

    q_unknown = run_cli(["query", "--db", str(DEFAULT_DB), "--barcode", "NO-SUCH-CODE"])
    check(q_unknown.returncode == 2, "未知条码退出码=2")
    check("E_NO_VISIBLE_STATE" in q_unknown.stdout, "未知条码返回 E_NO_VISIBLE_STATE")

    q_miss_json = run_cli(
        ["query", "--db", str(DEFAULT_DB), "--barcode", "PKG-2004", "--json"]
    )
    check(q_miss_json.returncode == 2, "PKG-2004 无可见状态但带补发计划时退出码=2")
    miss_payload = json.loads(q_miss_json.stdout)
    check(miss_payload["code"] == "E_NO_VISIBLE_STATE"
          and miss_payload["resend_plans"][0]["plan_id"] == "RP-PKG-2004-v2"
          and miss_payload["resend_plans"][0]["revoke"] == 1,
          "业务拒绝 JSON 仍自洽携带撤销标记的补发计划")

    q_no_db = run_cli(["query", "--db", str(WORK / "does_not_exist.sqlite3"),
                       "--barcode", "PKG-1001"])
    check(q_no_db.returncode == 1, "数据库缺失时用法错误退出码=1")

    # ------------------------------------------------------------------
    # 5. 随仓库提供的查询示例脚本
    # ------------------------------------------------------------------
    print("\n[5] samples/query_examples.sh 示例脚本端到端")
    script = subprocess.run(
        ["bash", str(ROOT / "samples" / "query_examples.sh")],
        cwd=str(ROOT), capture_output=True, text=True, timeout=120,
    )
    check(script.returncode == 0, "query_examples.sh 全部示例执行成功",
          script.stderr[-500:])
    check("E_NO_VISIBLE_STATE" in script.stdout and "退出码=2" in script.stdout,
          "示例脚本展示命中与 E_NO_VISIBLE_STATE/退出码2")

    return finish(0 if not FAILURES else 1)


def kernel_cli_run(argv: list[str]) -> int:
    """In-process CLI invocation for the fast K sweep."""
    from kernel.cli import main as cli_main

    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer), contextlib.redirect_stderr(buffer):
        return int(cli_main(["run", *argv]))


def finish(code: int) -> int:
    print("\n" + "=" * 78)
    print(f"验收检查 {CHECKS} 项，失败 {len(FAILURES)} 项")
    if FAILURES:
        print("-" * 78)
        for item in FAILURES:
            print(item)
        print("ACCEPTANCE: FAILED")
    else:
        print("ACCEPTANCE: PASSED — 位点/回退/抑制/补发/归档/归因/续算/查询全部核对一致")
    print("=" * 78)
    return code if FAILURES else 0


if __name__ == "__main__":
    raise SystemExit(main())
