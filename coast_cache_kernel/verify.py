#!/usr/bin/env python3
"""验收脚本：对 run.py 产出的链路做独立核对，并内置并发场景与重复运行比对。

用法: python3 verify.py
若 output/run_summary.json 不存在，会自动先调用 run.py。
退出码 0 表示全部验收项通过。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.abspath(__file__))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from coast_cache.generator import generate_dataset  # noqa: E402
from coast_cache.inference import infer_level  # noqa: E402
from coast_cache.kernel import CacheKernel  # noqa: E402
from coast_cache.metrics import recompute_metrics_from_log  # noqa: E402
from coast_cache.pipeline import run_pipeline  # noqa: E402
from coast_cache.spec import (  # noqa: E402
    BUSINESS_CODE_DIVERGE,
    cache_key,
    read_jsonl,
    write_json,
)
from coast_cache.timeline import active_version_at  # noqa: E402

DATA_DIR = os.path.join(ROOT, "data")
OUT_DIR = os.path.join(ROOT, "output")


class Report:
    def __init__(self) -> None:
        self.checks: list[dict] = []

    def check(self, name: str, ok: bool, detail: str = "") -> bool:
        self.checks.append({"check": name, "passed": bool(ok), "detail": detail})
        flag = "PASS" if ok else "FAIL"
        print(f"[{flag}] {name}" + (f" -- {detail}" if detail and not ok else ""))
        if not ok:
            print(f"       detail: {detail}")
        return ok

    @property
    def all_passed(self) -> bool:
        return all(item["passed"] for item in self.checks)


def load_json(path: str):
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def ensure_run() -> None:
    if os.path.exists(os.path.join(OUT_DIR, "run_summary.json")):
        return
    print("未发现 output/run_summary.json，先执行 run.py ...")
    result = subprocess.run([sys.executable, os.path.join(ROOT, "run.py")], cwd=ROOT)
    if result.returncode != 0:
        raise SystemExit("run.py 执行失败，无法验收")


def check_generator_byte_identical(report: Report) -> None:
    tmp_dir = tempfile.mkdtemp(prefix="detgen_", dir=OUT_DIR)
    try:
        generate_dataset(tmp_dir)
        names = sorted(os.listdir(DATA_DIR))
        same = True
        details = []
        for name in names:
            main_path = os.path.join(DATA_DIR, name)
            new_path = os.path.join(tmp_dir, name)
            if not os.path.isfile(main_path):
                continue
            if not os.path.exists(new_path):
                same = False
                details.append(f"缺少 {name}")
                continue
            with open(main_path, "rb") as fh:
                main_bytes = fh.read()
            with open(new_path, "rb") as fh:
                new_bytes = fh.read()
            if main_bytes != new_bytes:
                same = False
                details.append(f"{name} 字节不一致")
        report.check(
            "生成器同种子逐字节一致",
            same and len(names) >= 6,
            "; ".join(details) or f"比对 {len(names)} 个文件",
        )
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def check_keys(report: Report, run_summary: dict, requests: list[dict], events: list[dict]) -> None:
    distribution = load_json(os.path.join(OUT_DIR, "key_distribution.json"))
    integrity = distribution["integrity_check"]
    report.check(
        "键稳定性与版本区分性",
        integrity["stable_same_region_version_key"]
        and integrity["different_versions_different_keys"],
        json.dumps(integrity, ensure_ascii=False),
    )

    # 独立重算每条请求的键并与日志一致；首现终端/时刻可核对。
    key_rows = {row["cache_key"]: row for row in distribution["keys"]}
    first_seen: dict[str, dict] = {}
    mismatches = []
    for req in sorted(requests, key=lambda r: (r["timestamp"], r["request_id"])):
        version = active_version_at(events, req["region_code"], req["timestamp"])
        key = cache_key(req["region_code"], version)
        logged_key = None
        # request_log 中每条请求带 cache_key，按 request_id 关联。
        if key not in first_seen:
            first_seen[key] = {
                "request_id": req["request_id"],
                "terminal_id": req["terminal_id"],
                "timestamp": req["timestamp"],
                "time_iso": req["time_iso"],
            }
    request_rows = read_jsonl(os.path.join(OUT_DIR, "request_log.jsonl"))
    log_by_request = {row["request_id"]: row for row in request_rows}
    for req in requests:
        version = active_version_at(events, req["region_code"], req["timestamp"])
        expected_key = cache_key(req["region_code"], version)
        logged = log_by_request[req["request_id"]]
        if logged["cache_key"] != expected_key or logged["model_version"] != version:
            mismatches.append(req["request_id"])
    report.check("请求键与事件重放独立一致", not mismatches, f"不一致请求: {mismatches[:5]}")

    first_meta_ok = True
    detail = ""
    for key, seen in first_seen.items():
        row = key_rows.get(key)
        if not row:
            first_meta_ok = False
            detail = f"分布缺少键 {key}"
            break
        if (row["first_seen_request_id"] != seen["request_id"]
                or row["first_seen_terminal_id"] != seen["terminal_id"]
                or abs(row["first_seen_at"] - seen["timestamp"]) > 1e-9):
            first_meta_ok = False
            detail = f"键 {key} 首现元数据不一致: 分布={row['first_seen_request_id']}/{row['first_seen_terminal_id']} " \
                     f"独立={seen['request_id']}/{seen['terminal_id']}"
            break
    report.check("每条键首现终端与时刻记录正确", first_meta_ok, detail)
    report.check(
        "键分布摘要区域数/版本数合理",
        distribution["distinct_key_count"] == run_summary["run_counts"]["distinct_keys"]
        and distribution["distinct_key_count"] >= 6,
        f"distinct_keys={distribution['distinct_key_count']}",
    )


def check_evictions_and_ordering(report: Report) -> None:
    evictions = read_jsonl(os.path.join(OUT_DIR, "eviction_log.jsonl"))
    seqs = [row["eviction_seq"] for row in evictions]
    report.check(
        "驱逐次序从 1 严格递增且连续",
        seqs == list(range(1, len(seqs) + 1)),
        f"共 {len(seqs)} 次驱逐",
    )
    reasons = {row["reason"] for row in evictions}
    report.check("驱逐原因仅为 capacity/ttl", reasons <= {"capacity", "ttl"} and bool(reasons),
                  f"原因集合={reasons}")
    cap_count = sum(1 for row in evictions if row["reason"] == "capacity")
    ttl_count = sum(1 for row in evictions if row["reason"] == "ttl")
    report.check("容量 LRU 驱逐真实发生", cap_count >= 1, f"capacity={cap_count}")
    report.check("TTL 到期驱逐真实发生", ttl_count >= 1, f"ttl={ttl_count}")

    # 命中判定先于驱逐：任何命中请求自身的新鲜键不得出现在该请求触发的驱逐列表中。
    request_rows = read_jsonl(os.path.join(OUT_DIR, "request_log.jsonl"))
    violation = []
    for row in request_rows:
        if row["cache_hit"]:
            for ev in row.get("evictions", []):
                if ev["cache_key"] == row["cache_key"]:
                    violation.append(row["request_id"])
    report.check("命中判定发生在任何驱逐动作之前（命中键不被同轮驱逐）",
                 not violation, f"违规请求={violation[:5]}")

    # LRU 次序局部正确性：容量驱逐受害者的 LRU 时钟必须是当前最小。
    # 用内核直接构造确定性小场景验证（见 check_concurrency_scenario 也覆盖）。


def check_invalidation_and_reinfer(report: Report, events: list[dict], metrics: dict) -> None:
    invalidations = read_jsonl(os.path.join(OUT_DIR, "invalidation_log.jsonl"))
    update_events = [e for e in events if e["event_type"] == "MODEL_VERSION_UPDATE"]
    by_event = {row["event_id"]: row for row in invalidations}

    ok_count = len(invalidations) == len(update_events)
    detail = f"失效条目 {len(invalidations)} / 更新事件 {len(update_events)}"
    for event in update_events:
        record = by_event.get(event["event_id"])
        if record is None:
            ok_count = False
            detail += f"; 事件 {event['event_id']} 无受影响条目"
            continue
        expected_key = cache_key(event["region_code"], event["from_version"])
        if (record["cache_key"] != expected_key
                or record["removed_model_version"] != event["from_version"]
                or record["replacement_model_version"] != event["to_version"]):
            ok_count = False
            detail += f"; {event['event_id']} 失效归属不符"
    report.check("每次版本更新都使对应区域旧版本条目失效且清单准确", ok_count, detail)

    request_rows = read_jsonl(os.path.join(OUT_DIR, "request_log.jsonl"))
    reinfer_rows = [row for row in request_rows if row.get("reinfer_due_to_invalidation")]
    reinfer_ok = (
        len(reinfer_rows) == len(invalidations)
        and metrics["reinfer_requests_due_to_invalidation"] == len(reinfer_rows)
    )
    detail = f"重推理请求 {len(reinfer_rows)} / 失效条目 {len(invalidations)}"
    for row in reinfer_rows:
        event = next(e for e in events if e["event_id"] == row["invalidated_event_id"])
        if not (row["model_version"] == event["to_version"]
                and row["timestamp"] > float(event["timestamp"])
                and row["outcome"] == "miss"):
            reinfer_ok = False
            detail += f"; 标记请求 {row['request_id']} 归因错误"
    report.check("失效后同区域请求走直接推理并正确归因计数", reinfer_ok, detail)

    # 失效后不得返回旧版本结论：所有当前请求的版本路由均由事件重放决定（已在键检查覆盖），
    # 且结束时无旧版本驻留。
    run_summary = load_json(os.path.join(OUT_DIR, "run_summary.json"))
    report.check(
        "运行结束时缓存无旧版本归属残留",
        run_summary["residual_old_version_entries_at_end"] == 0
        and run_summary["invariant_checks"]["no_old_version_residue_after_run"],
        f"residual={run_summary['residual_old_version_entries_at_end']}",
    )


def check_divergence_and_truth(report: Report, data: dict) -> None:
    divergences = read_jsonl(os.path.join(OUT_DIR, "divergence_log.jsonl"))
    request_rows = read_jsonl(os.path.join(OUT_DIR, "request_log.jsonl"))
    requests_by_id = {req["request_id"]: req for req in data["requests"]}

    report.check("存在被保留的 E_DIVERGE 差异条目", len(divergences) >= 1,
                 f"差异条目数={len(divergences)}")
    required_fields = {
        "divergence_id", "region_code", "cache_key", "cache_model_version",
        "cache_level", "direct_level", "business_code", "retained",
    }
    fields_ok = all(required_fields.issubset(row) for row in divergences)
    code_ok = all(row["business_code"] == BUSINESS_CODE_DIVERGE and row["retained"]
                  and row["cache_level"] != row["direct_level"] for row in divergences)
    report.check("差异记录字段完整、业务码 E_DIVERGE 且保留", fields_ok and code_ok,
                 f"字段完整={fields_ok}, 码正确={code_ok}")

    div_by_request = {row["recorded_at_request_id"]: row for row in divergences}
    cross_ok = True
    cross_detail = ""
    for row in request_rows:
        if row["business_code"] == BUSINESS_CODE_DIVERGE:
            div = div_by_request.get(row["request_id"])
            if div is None or div["cache_level"] != row["cache_returned_level"] \
                    or div["direct_level"] != row["direct_level"]:
                cross_ok = False
                cross_detail = f"请求 {row['request_id']} 差异日志交叉核对失败"
                break
        elif row["cache_hit"] and row["business_code"] == "OK":
            if row["cache_returned_level"] != row["direct_level"]:
                cross_ok = False
                cross_detail = f"命中请求 {row['request_id']} 标记 OK 但等级不一致"
                break
    report.check("逐请求比对与差异日志交叉一致（不静默覆盖）", cross_ok, cross_detail)

    # 真值基准：真值表 == canonical 向量经同一推理服务的结果。
    regions = {r["region_code"]: r["canonical_feature_vector"] for r in data["regions"]["regions"]}
    truth = {(row["region_code"], row["model_version"]): row
             for row in data["truth"]["truth_table"]}
    truth_ok = True
    truth_detail = ""
    for (region, version), row in truth.items():
        level, score = infer_level(version, regions[region])
        if level != row["true_level"] or abs(score - row["canonical_score"]) > 1e-6:
            truth_ok = False
            truth_detail = f"{region}/{version}: 真值表={row['true_level']} 推理={level}"
            break
    report.check("区域真值等级与直接推理基准一致", truth_ok, truth_detail)

    # 每个键的首条请求写入的结论必须等于该区域该版本真值（首现向量已规范化为 canonical）。
    first_row_by_key: dict[str, dict] = {}
    for row in request_rows:
        first_row_by_key.setdefault(row["cache_key"], row)
    anchor_ok = True
    anchor_detail = ""
    for key, row in first_row_by_key.items():
        req = requests_by_id[row["request_id"]]
        level, _score = infer_level(row["model_version"], req["feature_vector"])
        expected = truth[(row["region_code"], row["model_version"])]["true_level"]
        if level != expected or row["cache_returned_level"] != expected:
            anchor_ok = False
            anchor_detail = (f"键 {key} 首请求 {row['request_id']} 缓存等级="
                             f"{row['cache_returned_level']} 直接={level} 真值={expected}")
            break
    report.check("每条键首条缓存结论对齐区域真值等级", anchor_ok, anchor_detail)

    # 每条请求的直接推理都可由请求向量独立复现。
    infer_ok = True
    infer_detail = ""
    for row in request_rows:
        req = requests_by_id[row["request_id"]]
        level, score = infer_level(row["model_version"], req["feature_vector"])
        if level != row["direct_level"] or abs(score - row["direct_score"]) > 1e-5:
            infer_ok = False
            infer_detail = f"请求 {row['request_id']} 直接推理复算不符"
            break
    report.check("全部请求的直接推理结果可独立复算", infer_ok, infer_detail)

    # 诊断视图包含全部差异键。
    view = load_json(os.path.join(OUT_DIR, "diagnostics_view.json"))
    view_keys = {row["cache_key"] for row in view["rows"]}
    div_keys = {row["cache_key"] for row in divergences}
    report.check("诊断视图覆盖全部差异键并给出处置判定",
                 div_keys.issubset(view_keys) and bool(view["clear_scope"]),
                 f"差异键 {len(div_keys)} / 视图键 {len(view_keys)} / scope={view['clear_scope']}")


def check_persistence_and_restart(report: Report) -> None:
    restore = load_json(os.path.join(OUT_DIR, "restart_restore.json"))
    run_summary = load_json(os.path.join(OUT_DIR, "run_summary.json"))
    report.check(
        "独立进程重启后按事件序列指纹恢复 SQLite 归属",
        restore["status"] == "RESTORED"
        and restore["restored_entry_count"] == run_summary["run_counts"]["final_resident_entries"]
        and restore["ownership_consistent"]
        and restore["applied_event_sequence_match"],
        f"status={restore['status']}, restored={restore.get('restored_entry_count')}, "
        f"resident={run_summary['run_counts']['final_resident_entries']}",
    )

    mismatch = load_json(os.path.join(OUT_DIR, "restore_mismatch_report.json"))
    report.check(
        "快照被替换时识别版本序列变化并丢弃旧归属记录",
        mismatch["status"] == "DISCARDED_OLD_OWNERSHIP"
        and mismatch["mismatch_detected"]
        and mismatch["discarded_ownership_entries"] > 0
        and mismatch["remaining_entries_after_discard"] == 0,
        json.dumps({k: mismatch[k] for k in (
            "mismatch_detected", "ownership_entries_before_discard",
            "discarded_ownership_entries", "remaining_entries_after_discard")}, ensure_ascii=False),
    )

    import sqlite3
    db_path = os.path.join(OUT_DIR, "cache_state.db")
    conn = sqlite3.connect(db_path)
    try:
        db_count = int(conn.execute("SELECT COUNT(*) FROM cache_entries").fetchone()[0])
        db_rows = [dict(zip(["key", "region", "version"], row)) for row in conn.execute(
            "SELECT cache_key, region_code, model_version FROM cache_entries")]
        event_count = int(conn.execute("SELECT COUNT(*) FROM applied_version_events").fetchone()[0])
        hash_meta = conn.execute(
            "SELECT meta_value FROM cache_meta WHERE meta_key='event_sequence_hash'").fetchone()
    finally:
        conn.close()
    expected_hash = run_summary["event_sequence_hash"]
    ownership_ok = all(
        cache_key(row["region"], row["version"]) == row["key"] for row in db_rows)
    report.check(
        "SQLite 条目数/版本归属/事件序列与运行终态一致",
        db_count == run_summary["run_counts"]["final_resident_entries"]
        and ownership_ok and event_count == 10 and hash_meta[0] == expected_hash,
        f"db_entries={db_count}, events={event_count}, ownership_ok={ownership_ok}",
    )


def check_metrics(report: Report) -> None:
    check = load_json(os.path.join(OUT_DIR, "metrics_check.json"))
    report.check("运行时累加值与请求日志独立复算逐项相等",
                 check["all_metrics_equal"],
                 "; ".join(f"{item['metric']}:{item['equal']}" for item in check["items"]))

    recomputed = recompute_metrics_from_log(os.path.join(OUT_DIR, "request_log.jsonl"))
    runtime = load_json(os.path.join(OUT_DIR, "metrics_runtime.json"))
    report.check(
        "三项核心指标口径数值合理",
        0.0 <= runtime["hit_rate"] <= 1.0
        and 0.0 < runtime["eviction_rate"] <= 1.0
        and 0.0 < runtime["reinfer_ratio"] <= 1.0
        and recomputed["hit_rate"] == runtime["hit_rate"],
        f"hit={runtime['hit_rate']}, evict={runtime['eviction_rate']}, "
        f"reinfer={runtime['reinfer_ratio']}",
    )


def check_concurrency_scenario(report: Report) -> None:
    """版本更新与容量满并发的确定性小场景：旧条目被失效/逐出，新条目保留。"""
    kernel = CacheKernel(capacity=3, ttl_seconds=1000.0)
    kernel.insert(cache_key("R1", "mv-1"), "R1", "mv-1", 1, 0.1, "fv", 0.0,
                  "REQ-A", "T01", 0.0, "REQ-A")
    kernel.insert(cache_key("R2", "mv-1"), "R2", "mv-1", 2, 0.2, "fv", 1.0,
                  "REQ-B", "T02", 1.0, "REQ-B")
    kernel.insert(cache_key("R3", "mv-1"), "R3", "mv-1", 0, -0.2, "fv", 2.0,
                  "REQ-C", "T03", 2.0, "REQ-C")
    assert len(kernel) == 3

    event = {"event_id": "EVT-T", "timestamp": 10.0, "time_iso": "t",
             "event_type": "MODEL_VERSION_UPDATE"}
    invalidated = kernel.invalidate_region("R1", "mv-2", event)
    report.check("并发场景：版本事件立即失效该区域旧条目",
                 len(invalidated) == 1
                 and invalidated[0]["cache_key"] == cache_key("R1", "mv-1")
                 and cache_key("R1", "mv-1") not in kernel.resident_keys(),
                 f"失效={[r['cache_key'] for r in invalidated]}")

    # 缓存仍满（2 条 + 新区域键），随后 R1 新版本请求写入触发 LRU。
    kernel.insert(cache_key("R4", "mv-1"), "R4", "mv-1", 3, 0.6, "fv", 11.0,
                  "REQ-D", "T04", 11.0, "REQ-D")
    _entry, cap_evictions = kernel.insert(cache_key("R1", "mv-2"), "R1", "mv-2", 2, 0.3,
                                          "fv", 12.0, "REQ-E", "T01", 12.0, "REQ-E")
    report.check(
        "并发场景：容量超限时 LRU 逐出最久未用的旧版本条目，新版本条目保留",
        len(cap_evictions) == 1
        and cap_evictions[0]["reason"] == "capacity"
        and cap_evictions[0]["cache_key"] == cache_key("R2", "mv-1")
        and cache_key("R1", "mv-2") in kernel.resident_keys()
        and cache_key("R1", "mv-1") not in kernel.resident_keys(),
        f"容量逐出={[r['cache_key'] for r in cap_evictions]}; 驻留={kernel.resident_keys()}",
    )

    current_versions = {"R1": "mv-2", "R2": "mv-1", "R3": "mv-1", "R4": "mv-1"}
    no_stale = all(
        entry.model_version == current_versions[entry.region_code]
        for entry in kernel.snapshot()
    )
    report.check("并发场景：最终驻留条目全部匹配当前版本归属", no_stale)


def check_repeat_run_identical(report: Report) -> None:
    repeat_dir = tempfile.mkdtemp(prefix="repeat_run_", dir=OUT_DIR)
    try:
        run_pipeline(DATA_DIR, repeat_dir)
        main_metrics = load_json(os.path.join(OUT_DIR, "metrics_runtime.json"))
        repeat_metrics = load_json(os.path.join(repeat_dir, "metrics_runtime.json"))
        metrics_same = main_metrics == repeat_metrics

        logs_same = True
        log_detail = []
        for name in ("request_log.jsonl", "eviction_log.jsonl", "invalidation_log.jsonl",
                     "divergence_log.jsonl", "key_distribution.json", "diagnostics_view.json"):
            with open(os.path.join(OUT_DIR, name), "rb") as fh:
                main_bytes = fh.read()
            with open(os.path.join(repeat_dir, name), "rb") as fh:
                repeat_bytes = fh.read()
            if main_bytes != repeat_bytes:
                logs_same = False
                log_detail.append(name)
        report.check("重复运行统计与逐请求日志逐项相等",
                     metrics_same and logs_same,
                     f"metrics_same={metrics_same}; 差异文件={log_detail}")
    finally:
        shutil.rmtree(repeat_dir, ignore_errors=True)


def main() -> int:
    ensure_run()
    report = Report()
    data = load_dataset_like()
    run_summary = load_json(os.path.join(OUT_DIR, "run_summary.json"))
    events = data["version_events"]["events"]

    check_generator_byte_identical(report)
    check_keys(report, run_summary, data["requests"], events)
    check_evictions_and_ordering(report)
    check_invalidation_and_reinfer(report, events, run_summary["metrics"])
    check_divergence_and_truth(report, data)
    check_persistence_and_restart(report)
    check_metrics(report)
    check_concurrency_scenario(report)
    check_repeat_run_identical(report)

    acceptance = {
        "all_passed": report.all_passed,
        "check_count": len(report.checks),
        "passed_count": sum(1 for item in report.checks if item["passed"]),
        "checks": report.checks,
        "acceptance_focus": [
            "区域真值等级与直接推理基准核对缓存返回一致性",
            "版本更新与容量满并发时旧条目被逐出/失效",
            "重复运行统计逐项相等",
            "同种子生成逐字节一致",
            "SQLite 重启恢复与事件序列匹配/快照替换丢弃",
        ],
    }
    write_json(os.path.join(OUT_DIR, "acceptance_report.json"), acceptance)
    print("\n" + "=" * 72)
    print(f"验收结果: {acceptance['passed_count']}/{acceptance['check_count']} 通过 "
          f"-> {os.path.join(OUT_DIR, 'acceptance_report.json')}")
    if not report.all_passed:
        print("存在失败项，请查看 output/acceptance_report.json")
        return 1
    print("全部验收项通过。")
    return 0


def load_dataset_like() -> dict:
    return {
        "requests": read_jsonl(os.path.join(DATA_DIR, "requests.jsonl")),
        "version_events": load_json(os.path.join(DATA_DIR, "version_events.json")),
        "regions": load_json(os.path.join(DATA_DIR, "regions.json")),
        "truth": load_json(os.path.join(DATA_DIR, "truth_levels.json")),
    }


if __name__ == "__main__":
    raise SystemExit(main())
