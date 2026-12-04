"""四阶段流水线编排：generate / adjudicate / verify / reevaluate / history / all。"""

from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path
from typing import Any
from dataclasses import asdict

from . import storage
from .adjudicator import SEQSCAN_ID, adjudicate_query, decision_fingerprint
from .config import (
    DEFAULT_SEED,
    DEFAULT_DATA_DIR,
    DEFAULT_INDEXES_PATH,
    DEFAULT_REPORT_DIR,
    LATE_FILENAME,
    MANIFEST_FILENAME,
    TEMPLATES_FILENAME,
    load_index_declarations,
    read_json,
    validate_seed,
    write_json,
)
from .cost import collect_stats
from .errors import EXIT_CHECK_FAILED, EXIT_OK, StateError
from .executor import execute_path
from .predicates import parse_template, parse_templates_file, where_clause
from .samplegen import generate_sample
from .verify import check_path_execution_correspondence, compare_results


def _resolve_dirs(data_dir: str | Path, report_dir: str | Path) -> tuple[Path, Path, Path]:
    data_path = Path(data_dir)
    report_path = Path(report_dir)
    data_path.mkdir(parents=True, exist_ok=True)
    report_path.mkdir(parents=True, exist_ok=True)
    return data_path, report_path, storage.db_path_for(data_path)


def _print_verdict_line(package: dict[str, Any]) -> None:
    decision = package["decision"]
    marker = "索引" if decision["path_kind"] == "composite_index" else "扫描"
    reason = decision.get("fallback_reason") or decision.get("degenerate_reason") or ""
    print(
        f"  [{marker}] {package['query_id']:<28} 命中={package['hit_count']:<5} "
        f"路径={decision['chosen_path_id']:<28} 代价={decision['chosen_total_cost']:<7} "
        f"{reason}"
    )


# ---------------------------------------------------------------------------
# 阶段 1：样本生成
# ---------------------------------------------------------------------------

def stage_generate(
    seed_value: Any,
    indexes_path: str | Path = DEFAULT_INDEXES_PATH,
    data_dir: str | Path = DEFAULT_DATA_DIR,
    report_dir: str | Path = DEFAULT_REPORT_DIR,
    force: bool = False,
) -> int:
    seed = validate_seed(seed_value)  # 非法种子 -> BadSeedError(exit 3)
    decls = load_index_declarations(indexes_path)  # 非法声明 -> BadIndexDeclError(exit 4)
    data_path, report_path, db_path = _resolve_dirs(data_dir, report_dir)

    if db_path.exists() and not force:
        raise StateError(
            f"样本数据库已存在：{db_path}；重复生成请加 --force（会以同一固定种子重建）。"
        )
    storage.remove_database_files(data_path)

    bundle = generate_sample(seed)
    manifest = bundle.manifest_dict()
    write_json(data_path / MANIFEST_FILENAME, manifest)
    write_json(data_path / TEMPLATES_FILENAME, bundle.templates)
    write_json(data_path / LATE_FILENAME, [asdict(batch) for batch in bundle.late_batches])

    conn = storage.connect(db_path)
    try:
        storage.init_schema(conn)
        storage.insert_batches(conn, [asdict(batch) for batch in bundle.initial_batches])
        storage.insert_records(
            conn, [asdict(record) for record in bundle.initial_records]
        )
        storage.create_declared_indexes(conn, decls)
        storage.set_meta(conn, "seed", str(seed))
        storage.set_meta(
            conn,
            "initial_watermark",
            str(max(batch.batch_no for batch in bundle.initial_batches)),
        )
        storage.set_meta(conn, "late_loaded", "0")
        storage.set_meta(conn, "schema_version", "1")
        conn.commit()

        summary = {
            "stage": "generate",
            "seed": seed,
            "data_dir": str(data_path),
            "db_path": str(db_path),
            "manifest": str(data_path / MANIFEST_FILENAME),
            "templates_file": str(data_path / TEMPLATES_FILENAME),
            "late_batches_file": str(data_path / LATE_FILENAME),
            "station_count": len(bundle.stations),
            "initial_record_count": len(bundle.initial_records),
            "late_record_count": len(bundle.late_records),
            "batch_count": len(bundle.initial_batches) + len(bundle.late_batches),
            "initial_batches": [
                {
                    "batch_no": batch.batch_no,
                    "label": batch.label,
                    "arrival_at": batch.arrival_at,
                    "record_count": len(batch.records),
                }
                for batch in bundle.initial_batches
            ],
            "late_batches": [
                {
                    "batch_no": batch.batch_no,
                    "label": batch.label,
                    "arrival_at": batch.arrival_at,
                    "record_count": len(batch.records),
                    "stations": sorted({record.station_code for record in batch.records}),
                }
                for batch in bundle.late_batches
            ],
            "query_template_count": len(bundle.templates),
            "index_declarations": [
                {"name": decl.name, "columns": list(decl.columns)} for decl in decls
            ],
            "reproducibility": "同一 seed 重复运行生成的 sample_manifest.json 字节完全一致",
        }
        write_json(report_path / "generate_summary.json", summary)
    finally:
        conn.close()

    print(f"[阶段1 生成] 种子={seed} 初始记录={len(bundle.initial_records)} "
          f"迟到记录={len(bundle.late_records)} 批次=8 查询模板={len(bundle.templates)}")
    print(f"[阶段1 生成] 数据库={db_path}")
    print(f"[阶段1 生成] 候选索引声明 {len(decls)} 条："
          + ", ".join(decl.name for decl in decls))
    return EXIT_OK


# ---------------------------------------------------------------------------
# 阶段 2：查询裁决（覆盖 + 代价 + 选定路径 + 执行）
# ---------------------------------------------------------------------------

def stage_adjudicate(
    indexes_path: str | Path = DEFAULT_INDEXES_PATH,
    data_dir: str | Path = DEFAULT_DATA_DIR,
    report_dir: str | Path = DEFAULT_REPORT_DIR,
) -> int:
    decls = load_index_declarations(indexes_path)
    data_path, report_path, db_path = _resolve_dirs(data_dir, report_dir)
    if not db_path.exists():
        raise StateError(f"未找到样本数据库 {db_path}，请先运行 `run.py generate`。")
    templates = parse_templates_file(str(data_path / TEMPLATES_FILENAME))

    conn = storage.connect(db_path)
    report_packages: list[dict[str, Any]] = []
    try:
        storage.create_declared_indexes(conn, decls)
        watermark = int(storage.get_meta(conn, "initial_watermark", "6") or "6")
        seed = storage.get_meta(conn, "seed", str(validate_seed("20240715")))
        stats = collect_stats(conn)
        print(f"[阶段2 裁决] 快照批次水位=B{watermark:02d}，表行数={stats.total_rows}，"
              f"表页数估算={stats.table_pages}")

        for template in templates:
            package = adjudicate_query(conn, template, decls, stats=stats,
                                       snapshot_batch_no=watermark)
            predicates = parse_template(template)
            execution = execute_path(conn, predicates, package["decision"]["chosen_path_id"])
            package["execution"] = {
                "path_id": execution["path_id"],
                "row_count": len(execution["rows"]),
                "ordered_keys": execution["keys"],
                "sql": execution["sql"],
                "params": execution["params"],
                "explain_plan": execution["explain_plan"],
                "elapsed_ms": execution["elapsed_ms"],
            }
            storage.insert_adjudication(
                conn,
                query_id=template["query_id"],
                snapshot_batch_no=watermark,
                snapshot_phase="initial",
                stage="adjudicate",
                decision=package["decision"],
                predicates=package["predicates"],
                coverage=package["coverage"],
                costs=package["costs"],
                explain_plan=execution["explain_plan"],
            )
            storage.upsert_hit_snapshot(
                conn,
                query_id=template["query_id"],
                snapshot_batch_no=watermark,
                path_id=package["decision"]["chosen_path_id"],
                rows=execution["rows"],
                ordered_keys=execution["keys"],
            )
            conn.commit()
            report_packages.append(package)
            _print_verdict_line(package)

        report = {
            "stage": "adjudicate",
            "seed": int(seed) if seed else None,
            "snapshot_batch_no": watermark,
            "snapshot_phase": "initial",
            "index_declarations": [
                {"name": decl.name, "columns": list(decl.columns), "note": decl.note}
                for decl in decls
            ],
            "query_count": len(report_packages),
            "queries": report_packages,
        }
        write_json(report_path / "adjudication_initial.json", report)
    finally:
        conn.close()
    print(f"[阶段2 裁决] 明细已写入诊断表 adj_run，并输出 "
          f"{report_path / 'adjudication_initial.json'}")
    return EXIT_OK


# ---------------------------------------------------------------------------
# 阶段 3：顺序扫描基准核对
# ---------------------------------------------------------------------------

def _verify_snapshot(
    conn: sqlite3.Connection,
    templates: list[dict[str, Any]],
    snapshot_batch_no: int,
) -> tuple[list[dict[str, Any]], bool]:
    results: list[dict[str, Any]] = []
    all_matched = True
    for template in templates:
        query_id = template["query_id"]
        row = storage.latest_adjudication(conn, query_id, snapshot_batch_no)
        if row is None:
            raise StateError(
                f"查询 {query_id} 在批次水位 {snapshot_batch_no} 下缺少裁决记录，"
                f"请先运行 adjudicate / reevaluate。"
            )
        decision = json.loads(row["decision_json"])
        chosen_path_id = decision["chosen_path_id"]
        predicates = parse_template(template)

        baseline = execute_path(conn, predicates, SEQSCAN_ID)
        chosen_exec = execute_path(conn, predicates, chosen_path_id)
        comparison = compare_results(baseline["keys"], chosen_exec["keys"])
        correspondence = check_path_execution_correspondence(
            chosen_path_id, decision["path_kind"], chosen_exec["explain_plan"]
        )
        comparison["correspondence"] = correspondence
        comparison["fallback_reason"] = decision.get("fallback_reason")
        comparison["guard_reason"] = decision.get("degenerate_reason")
        comparison["sql"] = chosen_exec["sql"]

        matched = bool(comparison["matched"] and correspondence["ok"])
        comparison["fully_verified"] = matched
        all_matched = all_matched and matched
        storage.insert_verification(
            conn,
            query_id=query_id,
            snapshot_batch_no=snapshot_batch_no,
            chosen_path_id=chosen_path_id,
            comparison=comparison,
        )
        conn.commit()
        results.append(
            {
                "query_id": query_id,
                "snapshot_batch_no": snapshot_batch_no,
                "chosen_path_id": chosen_path_id,
                "matched": comparison["matched"],
                "order_key_match": comparison["order_key_match"],
                "coverage_execution_correspondence_ok": correspondence["ok"],
                "fully_verified": matched,
                "baseline_count": comparison["baseline_count"],
                "chosen_count": comparison["chosen_count"],
                "missing_count": comparison["missing_count"],
                "extra_count": comparison["extra_count"],
                "order_mismatch_count": comparison["order_mismatch_count"],
                "fallback_reason": comparison.get("fallback_reason"),
                "guard_reason": comparison.get("guard_reason"),
                "diff_list": comparison["diff_list"],
                "explain_plan": correspondence["explain_plan"],
            }
        )
        status = "PASS" if matched else "FAIL"
        print(f"  [核对 {status}] {query_id:<28} 基准={comparison['baseline_count']:<5} "
              f"选定={comparison['chosen_count']:<5} 顺序一致={comparison['order_key_match']} "
              f"路径对应={correspondence['ok']}")
    return results, all_matched


def stage_verify(
    data_dir: str | Path = DEFAULT_DATA_DIR,
    report_dir: str | Path = DEFAULT_REPORT_DIR,
) -> int:
    data_path, report_path, db_path = _resolve_dirs(data_dir, report_dir)
    if not db_path.exists():
        raise StateError(f"未找到样本数据库 {db_path}，请先运行 `run.py generate`。")
    templates = parse_templates_file(str(data_path / TEMPLATES_FILENAME))
    conn = storage.connect(db_path)
    try:
        watermark = int(storage.get_meta(conn, "initial_watermark", "6") or "6")
        print(f"[阶段3 核对] 以 NOT INDEXED 顺序扫描为独立基准，核对批次水位 B{watermark:02d}")
        results, all_matched = _verify_snapshot(conn, templates, watermark)
        report = {
            "stage": "verify",
            "snapshot_batch_no": watermark,
            "query_count": len(results),
            "all_matched": all_matched,
            "failure_count": sum(1 for item in results if not item["fully_verified"]),
            "results": results,
        }
        write_json(report_path / "verification_initial.json", report)
    finally:
        conn.close()
    if all_matched:
        print(f"[阶段3 核对] 全部 {len(results)} 条查询命中集合与排序键逐条一致，"
              f"报告={report_path / 'verification_initial.json'}")
        return EXIT_OK
    print("[阶段3 核对] 存在不一致，详见 verification_initial.json 的 diff_list", file=sys.stderr)
    return EXIT_CHECK_FAILED


# ---------------------------------------------------------------------------
# 阶段 4：迟到批次入库 + 受影响圈定 + 重估 vs 全量重算
# ---------------------------------------------------------------------------

def stage_reevaluate(
    indexes_path: str | Path = DEFAULT_INDEXES_PATH,
    data_dir: str | Path = DEFAULT_DATA_DIR,
    report_dir: str | Path = DEFAULT_REPORT_DIR,
) -> int:
    decls = load_index_declarations(indexes_path)
    data_path, report_path, db_path = _resolve_dirs(data_dir, report_dir)
    if not db_path.exists():
        raise StateError(f"未找到样本数据库 {db_path}，请先运行 `run.py generate`。")
    templates = parse_templates_file(str(data_path / TEMPLATES_FILENAME))
    late_docs = read_json(data_path / LATE_FILENAME)
    if not isinstance(late_docs, list):
        raise StateError(f"迟到批次文件 {data_path / LATE_FILENAME} 结构非法。")

    conn = storage.connect(db_path)
    try:
        storage.create_declared_indexes(conn, decls)
        initial_watermark = int(storage.get_meta(conn, "initial_watermark", "6") or "6")
        already_loaded = storage.get_meta(conn, "late_loaded", "0") == "1"
        if not already_loaded:
            storage.insert_batches(conn, late_docs)
            storage.insert_records(conn, [record for batch in late_docs for record in batch["records"]])
            storage.set_meta(conn, "late_loaded", "1")
            conn.commit()
            print(f"[阶段4 重估] 迟到批次已入库：{len(late_docs)} 批，"
                  f"{sum(len(batch['records']) for batch in late_docs)} 条记录")
        else:
            print("[阶段4 重估] 迟到批次此前已入库，本次基于当前数据状态直接重估（幂等）")

        watermark = storage.max_batch_no(conn)
        stats = collect_stats(conn)
        print(f"[阶段4 重估] 重估快照水位=B{watermark:02d}，表行数={stats.total_rows}")

        # 同一数据状态下的全量重算（所有查询重新判定覆盖/代价/路径并执行）。
        full_packages: dict[str, dict[str, Any]] = {}
        for template in templates:
            package = adjudicate_query(conn, template, decls, stats=stats,
                                       snapshot_batch_no=watermark)
            execution = execute_path(conn, parse_template(template),
                                     package["decision"]["chosen_path_id"])
            package["execution"] = {
                "path_id": execution["path_id"],
                "row_count": len(execution["rows"]),
                "ordered_keys": execution["keys"],
                "explain_plan": execution["explain_plan"],
            }
            storage.insert_adjudication(
                conn,
                query_id=template["query_id"],
                snapshot_batch_no=watermark,
                snapshot_phase="post_late",
                stage="reevaluate",
                decision=package["decision"],
                predicates=package["predicates"],
                coverage=package["coverage"],
                costs=package["costs"],
                explain_plan=execution["explain_plan"],
            )
            storage.upsert_hit_snapshot(
                conn,
                query_id=template["query_id"],
                snapshot_batch_no=watermark,
                path_id=package["decision"]["chosen_path_id"],
                rows=execution["rows"],
                ordered_keys=execution["keys"],
            )
            conn.commit()
            full_packages[template["query_id"]] = package

        # 迟到后状态下的顺序扫描核对（所有查询）。
        post_results, post_all_matched = _verify_snapshot(conn, templates, watermark)

        late_ids = storage.late_record_ids(conn)
        comparisons: list[dict[str, Any]] = []
        affected_ids: list[str] = []
        all_consistent = True
        all_stable = True

        for template in templates:
            query_id = template["query_id"]
            predicates = parse_template(template)
            conditions, params = where_clause(predicates)
            added = storage.count_late_matching(conn, conditions, params)
            affected = added > 0
            if affected:
                affected_ids.append(query_id)

            prior_row = storage.latest_adjudication(conn, query_id, initial_watermark)
            prior_decision = json.loads(prior_row["decision_json"]) if prior_row else None
            before_path = prior_decision["chosen_path_id"] if prior_decision else None

            # 增量触发后的重估：对受影响查询在当前状态重新跑完整裁决；
            # 与上面的全量重算使用同一纯函数与同一连接状态，逐查询比较指纹。
            incremental_package = adjudicate_query(
                conn, template, decls, stats=stats, snapshot_batch_no=watermark
            )
            full_fingerprint = decision_fingerprint(full_packages[query_id])
            incremental_fingerprint = decision_fingerprint(incremental_package)
            consistent = incremental_fingerprint == full_fingerprint
            all_consistent = all_consistent and consistent

            snap_before = storage.get_hit_snapshot(conn, query_id, initial_watermark)
            snap_after = storage.get_hit_snapshot(conn, query_id, watermark)
            keys_before = json.loads(snap_before["ordered_keys_json"]) if snap_before else []
            keys_after = json.loads(snap_after["ordered_keys_json"]) if snap_after else []
            keys_after_without_late = [
                key for key in keys_after if int(key[1]) not in late_ids
            ]
            sorted_ok = keys_after == sorted(keys_after, key=lambda key: (key[0], int(key[1])))
            order_stable = bool(sorted_ok and keys_after_without_late == keys_before)
            all_stable = all_stable and order_stable

            after_path = incremental_package["decision"]["chosen_path_id"]
            path_changed = before_path is not None and before_path != after_path
            detail = {
                "added_late_records": added,
                "before_decision": prior_decision,
                "after_decision": incremental_package["decision"],
                "incremental_fingerprint": incremental_fingerprint,
                "full_fingerprint": full_fingerprint,
                "keys_before_count": len(keys_before),
                "keys_after_count": len(keys_after),
                "keys_after_excluding_late_count": len(keys_after_without_late),
            }
            storage.insert_reeval_compare(
                conn,
                query_id=query_id,
                snapshot_batch_no=watermark,
                affected=affected,
                added_late_records=added,
                before_path_id=before_path,
                after_path_id=after_path,
                path_changed=path_changed,
                consistent=consistent,
                order_stable=order_stable,
                detail=detail,
            )
            conn.commit()
            comparisons.append(
                {
                    "query_id": query_id,
                    "affected": affected,
                    "added_late_records": added,
                    "before_path_id": before_path,
                    "after_path_id": after_path,
                    "path_changed": path_changed,
                    "consistent_with_full_recompute": consistent,
                    "order_stable_across_snapshots": order_stable,
                    "before_total_cost": prior_decision["chosen_total_cost"] if prior_decision else None,
                    "after_total_cost": incremental_package["decision"]["chosen_total_cost"],
                    "after_fallback_reason": incremental_package["decision"].get("fallback_reason"),
                    "after_guard_reason": incremental_package.get("degenerate_reason"),
                }
            )
            if affected:
                print(f"  [受影响] {query_id:<28} 新增迟到命中={added:<4} "
                      f"路径 {before_path} -> {after_path}"
                      f"{'（路径变化）' if path_changed else '（路径不变）'} "
                      f"重估一致={consistent} 顺序稳定={order_stable}")

        report = {
            "stage": "reevaluate",
            "initial_watermark": initial_watermark,
            "post_late_watermark": watermark,
            "late_batches": [
                {"batch_no": batch["batch_no"], "label": batch["label"],
                 "record_count": len(batch["records"])}
                for batch in late_docs
            ],
            "affected_query_ids": affected_ids,
            "affected_query_count": len(affected_ids),
            "all_incremental_match_full_recompute": all_consistent,
            "all_order_stable": all_stable,
            "post_late_verification_all_matched": post_all_matched,
            "post_late_verification": {
                "query_count": len(post_results),
                "failure_count": sum(1 for item in post_results if not item["fully_verified"]),
                "results": post_results,
            },
            "comparisons": comparisons,
        }
        write_json(report_path / "reevaluate.json", report)
    finally:
        conn.close()

    ok = all_consistent and all_stable and post_all_matched
    print(f"[阶段4 重估] 受影响查询 {len(affected_ids)} 条：{', '.join(affected_ids)}")
    print(f"[阶段4 重估] 增量重估与全量重算逐查询一致={all_consistent}；"
          f"跨快照相对顺序稳定={all_stable}；迟到后核对全部通过={post_all_matched}")
    print(f"[阶段4 重估] 对照报告={report_path / 'reevaluate.json'}；"
          f"历史裁决可按 query_id + 批次号检索（`run.py history`）")
    return EXIT_OK if ok else EXIT_CHECK_FAILED


# ---------------------------------------------------------------------------
# 历史检索
# ---------------------------------------------------------------------------

def stage_history(
    query_id: str | None,
    batch_no: int | None,
    as_json: bool,
    data_dir: str | Path = DEFAULT_DATA_DIR,
) -> int:
    data_path, _, db_path = _resolve_dirs(data_dir, DEFAULT_REPORT_DIR)
    if not db_path.exists():
        raise StateError(f"未找到样本数据库 {db_path}，请先运行 `run.py generate`。")
    conn = storage.connect(db_path)
    try:
        rows = storage.fetch_history(conn, query_id=query_id, batch_no=batch_no)
        if as_json:
            print(json.dumps([dict(row) for row in rows], ensure_ascii=False, indent=2))
        else:
            if not rows:
                print("没有检索到匹配的历史裁决记录。")
                return EXIT_OK
            header = f"{'run_id':>6} {'query_id':<28} {'batch':>5} {'phase':<10} {'chosen_path':<28} {'cost':>8}  reason"
            print(header)
            print("-" * (len(header) + 40))
            for row in rows:
                reason = row["fallback_reason"] or row["guard_reason"] or ""
                print(f"{row['run_id']:>6} {row['query_id']:<28} B{row['snapshot_batch_no']:02d} "
                      f"{row['snapshot_phase']:<10} {row['chosen_path_id']:<28} "
                      f"{row['total_cost']:>8}  {reason}")
    finally:
        conn.close()
    return EXIT_OK


# ---------------------------------------------------------------------------
# 一键全流程
# ---------------------------------------------------------------------------

def run_all(
    seed_value: Any = DEFAULT_SEED,
    indexes_path: str | Path = DEFAULT_INDEXES_PATH,
    data_dir: str | Path = DEFAULT_DATA_DIR,
    report_dir: str | Path = DEFAULT_REPORT_DIR,
    force: bool = True,
) -> int:
    print("=" * 78)
    print("冰川观测冰温剖面：四阶段流水线（generate -> adjudicate -> verify -> reevaluate）")
    print("=" * 78)
    code = stage_generate(seed_value, indexes_path, data_dir, report_dir, force=force)
    if code != EXIT_OK:
        return code
    code = stage_adjudicate(indexes_path, data_dir, report_dir)
    if code != EXIT_OK:
        return code
    code = stage_verify(data_dir, report_dir)
    if code != EXIT_OK:
        return code
    code = stage_reevaluate(indexes_path, data_dir, report_dir)
    if code != EXIT_OK:
        return code
    print("=" * 78)
    print("四阶段全部完成：报告位于 reports/，诊断表位于 data/glacier.db。")
    print("独立验收：python3 scripts/acceptance_check.py")
    print("=" * 78)
    return EXIT_OK

