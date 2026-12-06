"""验收复算：独立重算引用完整性、核对构造场景与裁决、检查历史版本与确定性。"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from .canonical import canonical_json, read_json, read_jsonl, sha256_text, write_json
from .graph import detect_row_cycles
from .schema_loader import load_schema, primary_key, table_map

REPO_ROOT = Path(__file__).resolve().parent.parent
TEXT_ARTIFACT_SUFFIXES = {".json", ".jsonl", ".md", ".txt"}


class CheckRunner:
    def __init__(self) -> None:
        self.checks: list[dict[str, Any]] = []

    def check(self, name: str, passed: bool, detail: str) -> None:
        self.checks.append({"name": name, "passed": bool(passed), "detail": detail})

    def expect(self, name: str, condition: bool, detail: str) -> None:
        self.check(name, condition, detail)
        if not condition:
            raise AssertionError(f"{name} 失败：{detail}")


def _load(path: Path) -> Any:
    return read_json(path)


def _verify_diary_chain(entries: list[dict[str, Any]]) -> bool:
    prev = sha256_text("parts-import-check-diary-genesis")
    for entry in entries:
        if entry.get("prev_hash") != prev:
            return False
        unsigned = {k: v for k, v in entry.items() if k != "entry_hash"}
        if sha256_text(canonical_json(unsigned)) != entry.get("entry_hash"):
            return False
        prev = entry["entry_hash"]
    return True


def _independent_ri_recompute(schema: dict[str, Any], snapshot: dict[str, Any]) -> dict[str, Any]:
    """不经过 validate.py 的独立引用/唯一复算。"""
    tables = table_map(schema)
    pk_sets: dict[str, set[Any]] = {}
    for name, table in tables.items():
        pk = primary_key(table)
        pk_sets[name] = {row[pk] for row in snapshot["tables"][name]["rows"]}

    dangling: list[dict[str, Any]] = []
    for name, table in tables.items():
        pk = primary_key(table)
        for fk in table.get("foreign_keys", []):
            col = fk["columns"][0]
            target = fk["references"]["table"]
            path = f"{name}.{col} -> {target}.{fk['references']['columns'][0]}"
            for row in snapshot["tables"][name]["rows"]:
                value = row.get(col)
                if value is not None and value not in pk_sets[target]:
                    dangling.append({"path": path, "record": f"{name}:{row[pk]}", "key": value})

    unique_dups: list[dict[str, Any]] = []
    for name, table in tables.items():
        pk = primary_key(table)
        for uc in table.get("unique_constraints", []):
            cols = uc["columns"]
            groups: dict[tuple[Any, ...], list[Any]] = {}
            for row in snapshot["tables"][name]["rows"]:
                groups.setdefault(tuple(row[c] for c in cols), []).append(row[pk])
            for key, ids in groups.items():
                if len(ids) > 1:
                    unique_dups.append({"constraint": uc["name"], "key": list(key), "records": ids})

    cycles = detect_row_cycles(snapshot, schema)
    hard_cycles = [group for group in cycles if group["is_conflict"]]
    return {
        "dangling": dangling,
        "unique_dups": unique_dups,
        "hard_cycle_groups": [group["cycle_id"] for group in hard_cycles],
        "all_cycle_groups": [
            {"cycle_id": group["cycle_id"], "type": group["cycle_type"], "conflict": group["is_conflict"]}
            for group in cycles
        ],
    }


def _compare_artifact_trees(dir_a: Path, dir_b: Path) -> tuple[bool, list[str]]:
    def files(base: Path) -> dict[str, Path]:
        return {
            str(path.relative_to(base)): path
            for path in base.rglob("*")
            if path.is_file() and path.suffix in TEXT_ARTIFACT_SUFFIXES
        }

    files_a = files(dir_a)
    files_b = files(dir_b)
    differences: list[str] = []
    if set(files_a) != set(files_b):
        differences.append(f"文件集合不一致：仅A={sorted(set(files_a) - set(files_b))} 仅B={sorted(set(files_b) - set(files_a))}")
    for rel in sorted(set(files_a) & set(files_b)):
        if files_a[rel].read_bytes() != files_b[rel].read_bytes():
            differences.append(f"内容不一致：{rel}")
    return not differences, differences


def _run_cli(*args: str) -> subprocess.CompletedProcess:
    script = REPO_ROOT / "run_import.py"
    return subprocess.run(
        [sys.executable, str(script), *args],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )


def run_verification(
    main_run: Path,
    cross_run: Path,
    seed: int = 20261207,
    check_determinism: bool = True,
) -> dict[str, Any]:
    main_run = Path(main_run)
    cross_run = Path(cross_run)
    schema = load_schema()
    runner = CheckRunner()

    # 若产物缺失则自动补跑，保证 verify 可独立执行。
    if not (main_run / "run_summary.json").exists():
        proc = _run_cli("--scenario", "main", "--seed", str(seed), "--out-dir", str(main_run))
        runner.check("auto_run_main", proc.returncode == 0, proc.stdout[-500:] + proc.stderr[-500:])
    if not (cross_run / "run_summary.json").exists():
        proc = _run_cli("--scenario", "cross-rollback", "--seed", str(seed), "--out-dir", str(cross_run))
        runner.check("auto_run_cross", proc.returncode == 0, proc.stdout[-500:] + proc.stderr[-500:])

    required_main = [
        "schema_graph.json", "dependency_order.md", "events_main.jsonl", "events_followup.jsonl",
        "validation_report.json", "adjudication.json", "family_integrity_report.json",
        "pre_txn_snapshot.json", "candidate_snapshot.json", "disposition_snapshot.json",
        "post_commit_snapshot.json", "check_diary.jsonl", "check_diary.md", "row_versions.jsonl",
        "run_summary.json", "snapshots/index.json", "snapshots/version_1.json",
        "snapshots/version_2.json", "catalog.db",
    ]
    missing = [name for name in required_main if not (main_run / name).exists()]
    runner.check("main_artifacts_complete", not missing, f"缺失: {missing}" if missing else f"{len(required_main)} 类产物齐全")

    graph = _load(main_run / "schema_graph.json")
    order = graph["flat_table_order"]
    runner.check(
        "graph_topological_order",
        order.index("catalog_versions") < order.index("parts") and order.index("catalog_versions") < order.index("fitments"),
        f"扁平拓扑序={order}；循环SCC={[g['group_id'] for g in graph['cyclic_groups']]}",
    )
    cyclic_tables = {table for group in graph["cyclic_groups"] for table in group["tables"]}
    runner.check(
        "graph_cyclic_scc_declared",
        {"parts", "fitments"} <= cyclic_tables and bool(graph["commit_time_validation_order"]),
        f"循环组表={sorted(cyclic_tables)}；处理说明 {len(graph['commit_time_validation_order'])} 段",
    )

    main_events = read_jsonl(main_run / "events_main.jsonl")
    event_by_id = {event["event_id"]: event for event in main_events}
    seq_of_scenario: dict[str, list[int]] = {}
    for event in main_events:
        seq_of_scenario.setdefault(event.get("scenario", ""), []).append(event["seq"])
    runner.check(
        "seed_event_scenarios_present",
        all(tag in seq_of_scenario for tag in (
            "cycle_chain", "orphan_dangling_part", "unique_duplicate_first",
            "unique_duplicate_second", "immediate_unique_duplicate",
            "immediate_fk_missing_catalog", "catalog_update", "fitment_delete",
        )),
        f"事件 {len(main_events)} 条；场景序号 { {k: v for k, v in seq_of_scenario.items() if k} }",
    )

    validation = _load(main_run / "validation_report.json")
    orphans = validation["orphans"]
    orphan_ghost = [item for item in orphans if item["missing_key"] == "P-GHOST-404"]
    runner.expect(
        "orphan_ghost_detected",
        len(orphan_ghost) == 1
        and orphan_ghost[0]["source_record_id"] == "FT-ORPHAN"
        and orphan_ghost[0]["field_path"] == "fitments.part_id -> parts.part_id",
        f"孤儿清单={[(o['orphan_id'], o['source_record_id'], o['missing_key'], o['field_path']) for o in orphans]}",
    )

    cycle_groups = validation["cycle_groups"]
    hard_cycle = [g for g in cycle_groups if g["is_conflict"] and "fk_fitments_related" in g["constraints"]]
    expected_members = {"P-BAD-01", "P-BAD-02", "FT-CYC-A", "FT-CYC-B", "FT-CYC-C"}
    cycle_ok = False
    cycle_detail = ""
    for group in hard_cycle:
        member_ids = {member["record_id"] for member in group["members"]}
        has_related_path = any("fitments.related_fitment_id" in path for path in group["field_paths"])
        has_rep_cycle = any(
            {node["record_id"] for node in cycle["nodes"]} >= {"FT-CYC-A", "FT-CYC-B", "FT-CYC-C"}
            for cycle in group["representative_cycles"]
        )
        if expected_members <= member_ids and has_related_path and has_rep_cycle:
            cycle_ok = True
        cycle_detail = f"{group['cycle_id']} members={sorted(member_ids)} paths={group['field_paths']}"
    runner.expect("cycle_chain_detected", cycle_ok, cycle_detail or f"硬循环组={[g['cycle_id'] for g in hard_cycle]}")

    canonical_pairs = [g for g in cycle_groups if g["cycle_type"] == "canonical_reverse_pair" and not g["is_conflict"]]
    runner.check(
        "canonical_reverse_pair_not_conflict",
        any({"P-ENG-01", "FT-ENG-01"} <= {m["record_id"] for m in g["members"]} for g in canonical_pairs),
        f"标准反查对组={[g['cycle_id'] for g in canonical_pairs]}（标记为非冲突）",
    )

    unique_conflicts = validation["unique_conflicts"]
    dup = [c for c in unique_conflicts if c["key_values"] == ["P-BAD-01", "重复适配车型-DUP"]]
    expected_dup_seqs = sorted(seq_of_scenario.get("unique_duplicate_first", []) + seq_of_scenario.get("unique_duplicate_second", []))
    runner.expect(
        "unique_duplicate_with_occurrence_seqs",
        len(dup) == 1 and dup[0]["occurrence_seqs"] == expected_dup_seqs,
        f"唯一冲突={[(c['conflict_id'], c['key_values'], c['occurrence_seqs']) for c in unique_conflicts]}；期望序号={expected_dup_seqs}",
    )

    sorted_ok = (
        [item["field_path"] for item in orphans] == sorted(item["field_path"] for item in orphans)
        and [item["field_path"] for item in unique_conflicts]
        == sorted(item["field_path"] for item in unique_conflicts)
        and [group["field_paths"] for group in cycle_groups]
        == sorted(group["field_paths"] for group in cycle_groups)
    )
    runner.check("lists_stable_sorted_by_field_path", sorted_ok, "三类清单均按 field_path 稳定排序")

    rejections = validation.get("immediate_rejections", [])
    rej_scenarios = {item["scenario"] for item in rejections}
    runner.check(
        "immediate_constraints_abort_single_events",
        {"immediate_unique_duplicate", "immediate_fk_missing_catalog"} <= rej_scenarios
        and len(rejections) == 2,
        f"立即拒绝事件={[(r['stmt_seq'], r['scenario']) for r in rejections]}",
    )
    candidate = _load(main_run / "candidate_snapshot.json")
    candidate_part_ids = {row["part_id"] for row in candidate["tables"]["parts"]["rows"]}
    runner.check(
        "aborted_events_absent_from_candidate",
        "P-ENG-DUP-001" not in candidate_part_ids and "P-ENG-BADCV" not in candidate_part_ids,
        "被立即检查中止的两条部件事件未进入候选状态",
    )

    decision = _load(main_run / "adjudication.json")
    affected_ids = {item["record_id"] for item in decision["affected_record_ids"]}
    runner.expect(
        "main_adjudication_partial_commit_fbad",
        decision["verdict"] == "PARTIAL_COMMIT"
        and decision["rollback_families"] == ["F-BAD"]
        and {"FT-CYC-A", "FT-CYC-B", "FT-CYC-C", "FT-ORPHAN", "FT-DUP-1", "FT-DUP-2",
             "P-BAD-01", "P-BAD-02"} <= affected_ids
        and any(reason["code"] == "conflicts_isolated_to_single_family" for reason in decision["reasons"]),
        f"verdict={decision['verdict']} rollback={decision['rollback_families']} affected={sorted(affected_ids)}",
    )
    runner.check(
        "main_no_cross_family_edges",
        decision["isolation_analysis"]["cross_family_edges"] == [],
        f"跨族边={decision['isolation_analysis']['cross_family_edges']}",
    )

    disposition = _load(main_run / "disposition_snapshot.json")
    disp_rows = {(row["table"], row["record_id"]): row for row in disposition["rows"]}
    bad_disp = [row for row in disposition["rows"] if row["family_id"] == "F-BAD"]
    runner.check(
        "disposition_marks_committed_and_rolled_back",
        disposition["counts"]["rolled_back"] == len(bad_disp)
        and all(row["commit_status"] == "rolled_back" for row in bad_disp)
        and disposition["counts"]["committed"] > 0,
        f"处置计数={disposition['counts']}；F-BAD 行数={len(bad_disp)}",
    )
    version1 = _load(main_run / "snapshots" / "version_1.json")
    v1_part_families = {row.get("family_id") for row in version1["tables"]["parts"]["rows"]}
    v1_fit_ids = {row["fitment_id"] for row in version1["tables"]["fitments"]["rows"]}
    runner.check(
        "version1_excludes_rolled_back_fbad",
        "F-BAD" not in v1_part_families
        and not ({"FT-CYC-A", "FT-CYC-B", "FT-CYC-C", "FT-ORPHAN", "FT-DUP-1", "FT-DUP-2"} & v1_fit_ids)
        and {"FT-ENG-01", "FT-BRK-01", "FT-STR-01", "FT-ELE-01"} <= v1_fit_ids,
        f"v1 部件族={sorted(f for f in v1_part_families if f)}；适配数={len(v1_fit_ids)}",
    )

    recompute_v1 = _independent_ri_recompute(schema, version1)
    runner.expect(
        "independent_recompute_version1_clean",
        not recompute_v1["dangling"]
        and not recompute_v1["unique_dups"]
        and not recompute_v1["hard_cycle_groups"],
        f"独立复算：悬空={recompute_v1['dangling']}；唯一重复={recompute_v1['unique_dups']}；"
        f"硬循环={recompute_v1['hard_cycle_groups']}；全部环组={recompute_v1['all_cycle_groups']}",
    )

    # 当前 SQLite 库应等于最新版本 v2（B2 最后提交）。
    db_path = main_run / "catalog.db"
    uri = f"file:{db_path}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    db_mismatches: list[str] = []
    version2 = _load(main_run / "snapshots" / "version_2.json")
    for table in schema["tables"]:
        name = table["name"]
        pk = primary_key(table)
        cols = [col["name"] for col in table["columns"]]
        select_cols = ", ".join(f'"{col}"' for col in cols)
        raw = conn.execute(
            f'SELECT {select_cols} FROM "{name}" ORDER BY "{pk}"'
        ).fetchall()
        db_rows = [dict(zip(cols, row)) for row in raw]
        v2_rows = version2["tables"][name]["rows"]
        if db_rows != v2_rows:
            db_mismatches.append(name)
    conn.close()
    runner.check("sqlite_db_matches_latest_version2", not db_mismatches,
                 f"不一致表={db_mismatches}" if db_mismatches else "catalog.db 逻辑内容与 version_2 逐行一致")

    index = _load(main_run / "snapshots" / "index.json")
    runner.check(
        "version_index_increments_per_commit",
        [item["version"] for item in index["versions"]] == [1, 2]
        and index["current_version"] == 2
        and index["versions"][0]["batch_id"] == "B1-conflict-sample"
        and index["versions"][1]["batch_id"] == "B2-history-followup",
        f"版本索引={index['versions']}",
    )
    v2_fit_ids = {row["fitment_id"] for row in version2["tables"]["fitments"]["rows"]}
    runner.check(
        "history_lookup_version_differs",
        "FT-ENG-04" not in v1_fit_ids and "FT-ENG-04" in v2_fit_ids
        and "FT-BRK-03" in v2_fit_ids and "FT-STR-03" in v2_fit_ids,
        f"v1 适配 {len(v1_fit_ids)} 条；v2 适配 {len(v2_fit_ids)} 条，B2 增量可按版本回看",
    )

    diary_entries = read_jsonl(main_run / "check_diary.jsonl")
    runner.check("diary_hash_chain_valid", _verify_diary_chain(diary_entries),
                 f"日记 {len(diary_entries)} 条，哈希链校验通过")
    statement_entries = [e for e in diary_entries if e.get("kind") == "statement"]
    pending_ok = all(e.get("pending_checks") is not None and e.get("stmt_seq") is not None for e in statement_entries)
    kinds = {e.get("kind") for e in diary_entries}
    runner.check(
        "diary_records_every_step",
        pending_ok and {"batch_begin", "statement", "deferred_validation", "adjudication",
                        "family_rollback_executed", "commit"} <= kinds,
        f"语句条目 {len(statement_entries)} 条均含序号与待校验集合；日记类型={sorted(kinds)}",
    )
    rv_entries = read_jsonl(main_run / "row_versions.jsonl")
    rv_outcomes = {}
    for rv in rv_entries:
        rv_outcomes[rv["outcome"]] = rv_outcomes.get(rv["outcome"], 0) + 1
    runner.check(
        "row_versions_traceable",
        len(rv_entries) == len(statement_entries) - 2
        and rv_outcomes.get("committed", 0) > 0 and rv_outcomes.get("rolled_back", 0) > 0,
        f"行版本 {len(rv_entries)} 条，结局分布={rv_outcomes}（2 条立即中止事件不产生行版本）",
    )

    family_report = _load(main_run / "family_integrity_report.json")
    fam_by_id = {family["family_id"]: family for family in family_report["families"]}
    engine_f = fam_by_id.get("F-ENGINE", {})
    bad_f = fam_by_id.get("F-BAD", {})
    runner.check(
        "family_report_metrics",
        engine_f.get("missing_reverse_count") == 1
        and bad_f.get("dangling_fk_count") == 1
        and bad_f.get("cycle_member_count") == 5
        and bad_f.get("unique_conflict_count") == 1
        and bad_f.get("disposition") == "family_rolled_back",
        f"F-ENGINE 缺失反查={engine_f.get('missing_reverse_count')}；F-BAD 悬空={bad_f.get('dangling_fk_count')}、"
        f"循环成员={bad_f.get('cycle_member_count')}、唯一={bad_f.get('unique_conflict_count')}、处置={bad_f.get('disposition')}",
    )

    # ---------------- 跨族整体回滚样本 ----------------
    cross_required = ["validation_report.json", "adjudication.json", "pre_txn_snapshot.json",
                       "candidate_snapshot.json", "post_rollback_snapshot.json",
                       "check_diary.jsonl", "snapshots/index.json", "catalog.db"]
    cross_missing = [name for name in cross_required if not (cross_run / name).exists()]
    runner.check("cross_artifacts_complete", not cross_missing, f"缺失={cross_missing}")
    cross_decision = _load(cross_run / "adjudication.json")
    cross_validation = _load(cross_run / "validation_report.json")
    cross_cycle_cross = False
    for group in cross_validation["cycle_groups"]:
        if group["is_conflict"] and set(group["families"]) >= {"F-CROSS-A", "F-CROSS-B"}:
            cross_cycle_cross = True
    pre_hash = _load(cross_run / "pre_txn_snapshot.json")["content_hash"]
    post_hash = _load(cross_run / "post_rollback_snapshot.json")["content_hash"]
    cross_conn = sqlite3.connect(f"file:{cross_run / 'catalog.db'}?mode=ro", uri=True)
    cross_counts = {
        table["name"]: cross_conn.execute(
            f'SELECT COUNT(*) FROM "{table["name"]}"'
        ).fetchone()[0]
        for table in schema["tables"]
    }
    cross_conn.close()
    cross_index = _load(cross_run / "snapshots" / "index.json")
    cross_diary = read_jsonl(cross_run / "check_diary.jsonl")
    rollback_entries = [e for e in cross_diary if e.get("kind") == "rollback"]
    commit_entries = [e for e in cross_diary if e.get("kind") == "commit"]
    runner.expect(
        "cross_scenario_full_rollback",
        cross_decision["verdict"] == "FULL_ROLLBACK"
        and any(r["code"] == "conflicts_span_multiple_families" for r in cross_decision["reasons"])
        and cross_cycle_cross
        and pre_hash == post_hash
        and all(count == 0 for count in cross_counts.values())
        and cross_index["versions"] == [] and cross_index["current_version"] == 0
        and len(rollback_entries) == 1 and rollback_entries[0].get("state_match_pre_txn") is True
        and not commit_entries,
        f"verdict={cross_decision['verdict']}；跨族循环={cross_cycle_cross}；"
        f"前后快照哈希相等={pre_hash == post_hash}；库行数={cross_counts}；版本索引={cross_index['versions']}",
    )

    # ---------------- 确定性双跑 ----------------
    determinism_detail = "跳过"
    if check_determinism:
        with tempfile.TemporaryDirectory(prefix="parts-verify-det-") as tmp:
            tmp_path = Path(tmp)
            dir_a = tmp_path / "run_a"
            dir_b = tmp_path / "run_b"
            proc_a = _run_cli("--scenario", "main", "--seed", str(seed), "--out-dir", str(dir_a))
            proc_b = _run_cli("--scenario", "main", "--seed", str(seed), "--out-dir", str(dir_b))
            if proc_a.returncode != 0 or proc_b.returncode != 0:
                runner.check("determinism_reruns_exit_zero", False,
                             proc_a.stderr[-800:] + proc_b.stderr[-800:])
            else:
                equal, diffs = _compare_artifact_trees(dir_a, dir_b)
                runner.check("determinism_two_runs_identical", equal,
                             "两次独立重跑全部 JSON/JSONL/MD/TXT 逐字段一致" if equal else "; ".join(diffs[:5]))
                key_files = [
                    "validation_report.json", "adjudication.json", "family_integrity_report.json",
                    "check_diary.jsonl", "row_versions.jsonl", "run_summary.json",
                    "snapshots/version_1.json", "snapshots/version_2.json",
                ]
                drift = [name for name in key_files if not (main_run / name).exists()
                         or (main_run / name).read_bytes() != (dir_a / name).read_bytes()]
                runner.check(
                    "determinism_matches_inspected_artifacts",
                    not drift,
                    "种子与事件流一致时，受检产物与全新重跑逐字段一致" if not drift else f"漂移文件={drift}",
                )
                determinism_detail = "双跑一致且与受检产物一致"

    passed = sum(1 for check in runner.checks if check["passed"])
    total = len(runner.checks)
    report = {
        "all_passed": passed == total,
        "passed": passed,
        "total": total,
        "seed": seed,
        "determinism": determinism_detail,
        "checks": runner.checks,
    }
    report_path = REPO_ROOT / "output" / "verify_report.json"
    write_json(report_path, report)
    report["report_path"] = str(report_path)
    return report
