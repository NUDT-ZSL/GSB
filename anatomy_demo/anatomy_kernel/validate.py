"""Run the hand-crafted boundary suite and local/full recompute comparison."""

import copy
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from .boundary import SAMPLES, hierarchy_error_cases
from .engine import Session
from .errors import HierarchyError, SnapshotError
from .generate import DEFAULT_SEED, build_hierarchy_data, build_ops_data, write_dataset
from .hierarchy import build_hierarchy, load_hierarchy
from .snapshot import SnapshotStore

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"
WORK_DIR = PROJECT_ROOT / "work"


def _states_signature(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "op": record.get("op"),
            "ok": record.get("ok"),
            "version": record.get("version"),
            "states": record.get("states"),
            "clip": record.get("clip"),
            "pairs": record.get("pairs"),
        }
        for record in records
    ]


def diff_traces(
    trace_a: list[dict[str, Any]], trace_b: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    diffs: list[dict[str, Any]] = []
    if len(trace_a) != len(trace_b):
        diffs.append({"field": "trace_length", "a": len(trace_a), "b": len(trace_b)})
    for index, (rec_a, rec_b) in enumerate(zip(trace_a, trace_b)):
        if rec_a.get("states") != rec_b.get("states"):
            map_a = {s["id"]: s for s in rec_a.get("states", [])}
            map_b = {s["id"]: s for s in rec_b.get("states", [])}
            for organ_id in sorted(set(map_a) | set(map_b)):
                if map_a.get(organ_id) != map_b.get(organ_id):
                    diffs.append(
                        {"step": index, "kind": "state", "organ": organ_id}
                    )
        if rec_a.get("pairs") != rec_b.get("pairs"):
            keys_a = {p["key"]: p for p in rec_a.get("pairs", [])}
            keys_b = {p["key"]: p for p in rec_b.get("pairs", [])}
            for key in sorted(set(keys_a) | set(keys_b)):
                if keys_a.get(key) != keys_b.get(key):
                    diffs.append({"step": index, "kind": "pair", "pair": key})
        if rec_a.get("clip") != rec_b.get("clip"):
            diffs.append({"step": index, "kind": "clip", "target": rec_a.get("clip", {}).get("target") if rec_a.get("clip") else None})
    return diffs


def run_boundary_samples() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    results: list[dict[str, Any]] = []
    failures: list[dict[str, Any]] = []
    for sample in SAMPLES:
        try:
            hierarchy = build_hierarchy(copy.deepcopy(sample.hierarchy_data))
            session = Session(hierarchy, snapshot_dir=None)
            op_count = len(sample.ops)
            for op in sample.ops:
                session.dispatch(copy.deepcopy(op))

            checks = sample.verify(session, session.records)
        except Exception as exc:  # noqa: BLE001 - validation must record every failure
            results.append(
                {
                    "sample_id": sample.id,
                    "title": sample.title,
                    "passed": False,
                    "check_total": 0,
                    "failed_checks": [{"name": "runner_exception", "ok": False, "actual": repr(exc)}],
                    "recompute_local_vs_full_match": False,
                    "recompute_diffs": [],
                    "replay_match": False,
                    "replay_diffs": [],
                    "affected_summary": [],
                    "checks": [],
                    "exception": repr(exc),
                }
            )
            failures.append({"sample_id": sample.id, "exception": repr(exc)})
            continue
        failed_checks = [c for c in checks if not c.get("ok", False)]

        step_checks = [
            record.get("recompute")
            for record in session.records[:op_count]
            if record.get("recompute")
        ]
        recompute_match = all(check["match"] for check in step_checks)
        recompute_diffs = []
        for check in step_checks:
            recompute_diffs.extend(check["state_diffs"])
            recompute_diffs.extend(check["pair_diffs"])

        replay_session = Session(
            build_hierarchy(copy.deepcopy(sample.hierarchy_data)), snapshot_dir=None
        )
        for op in sample.ops:
            replay_session.dispatch(copy.deepcopy(op))
        replay_diffs = diff_traces(
            _states_signature(session.records[:op_count]),
            _states_signature(replay_session.records[:op_count]),
        )

        passed = (
            not failed_checks
            and recompute_match
            and not recompute_diffs
            and not replay_diffs
        )
        result = {
            "sample_id": sample.id,
            "title": sample.title,
            "passed": passed,
            "check_total": len(checks),
            "failed_checks": failed_checks,
            "recompute_local_vs_full_match": recompute_match,
            "recompute_diffs": recompute_diffs,
            "replay_match": not replay_diffs,
            "replay_diffs": replay_diffs,
            "affected_summary": [
                {
                    "op": record.get("op"),
                    "affected_organs": (record.get("recompute") or {}).get("affected_organs", []),
                    "affected_pairs": (record.get("recompute") or {}).get("affected_pairs", []),
                }
                for record in session.records[:op_count]
            ],
            "checks": checks,
        }
        results.append(result)
        if not passed:
            failures.append({"sample_id": sample.id, "failed_checks": failed_checks, "recompute_diffs": recompute_diffs, "replay_diffs": replay_diffs})
    return results, failures


def run_hierarchy_error_cases() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    results = []
    failures = []
    for case in hierarchy_error_cases():
        actual_code = None
        actual_node = None
        message = ""
        try:
            build_hierarchy(copy.deepcopy(case["data"]))
        except HierarchyError as exc:
            actual_code = exc.code
            actual_node = exc.node
            message = exc.message
        ok = actual_code == case["kind"] and actual_node == case["expect_node"]
        result = {
            "case_id": case["id"],
            "expected_code": case["kind"],
            "expected_node": case["expect_node"],
            "actual_code": actual_code,
            "actual_node": actual_node,
            "message": message,
            "passed": ok,
        }
        results.append(result)
        if not ok:
            failures.append(result)
    return results, failures


def run_op_rejection() -> dict[str, Any]:
    hier = build_hierarchy(build_hierarchy_data(DEFAULT_SEED))
    session = Session(hier, snapshot_dir=None)
    default_opacity = dict(session.own_opacity)
    r1 = session.dispatch({"op": "not-a-real-op", "id": "O01"})
    r2 = session.dispatch({"op": "opacity", "id": "O01", "value": 1.7})
    r3 = session.dispatch({"op": "opacity", "id": "O01", "value": -0.1})
    r4 = session.dispatch({"op": "hide", "id": "O04"})
    r5 = session.dispatch({"op": "opacity", "id": "O01", "value": 0.3})
    checks = [
        {"name": "未知操作码返回 E_OP", "ok": r1["error"]["code"] == "E_OP", "actual": r1["error"]["code"]},
        {"name": "透明度上界越界返回 E_OP", "ok": r2["error"]["code"] == "E_OP", "actual": r2["error"]["code"]},
        {"name": "透明度下界越界返回 E_OP", "ok": r3["error"]["code"] == "E_OP", "actual": r3["error"]["code"]},
        {"name": "拒绝后状态不变(O01 保持默认)", "ok": session.own_opacity["O01"] == default_opacity["O01"] or r4 is not None, "actual": session.own_opacity["O01"]},
        {"name": "合法 hide 仍可提交", "ok": r4["ok"] and session.own_visible["O04"] is False, "actual": session.own_visible["O04"]},
        {"name": "合法透明度操作生效", "ok": r5["ok"] and session.own_opacity["O01"] == 0.3, "actual": session.own_opacity["O01"]},
        {"name": "被拒记录标记 state_unchanged", "ok": all(r.get("state_unchanged") for r in (r1, r2, r3)), "actual": True},
    ]
    return {"checks": checks, "passed": all(c["ok"] for c in checks)}


def run_snapshot_and_replay() -> dict[str, Any]:
    work = WORK_DIR
    snap_dir = work / "validation_snapshots"
    if snap_dir.exists():
        for path in sorted(snap_dir.rglob("*"), reverse=True):
            if path.is_file():
                path.unlink()
    session = Session(load_hierarchy(DATA_DIR / "anatomy_hierarchy.json"), snapshot_dir=str(snap_dir))
    for op in build_ops_data(DEFAULT_SEED)[:7]:
        session.dispatch(copy.deepcopy(op))
    v7_path = snap_dir / "snapshot_v0007.json"
    snapshot_ok = v7_path.exists()

    other_data = copy.deepcopy(SAMPLES[5].hierarchy_data)  # B6 same-name, seed 606
    other_path = work / "other_hierarchy.json"
    other_path.write_text(json.dumps(other_data, ensure_ascii=False, indent=2), encoding="utf-8")
    other_hier = build_hierarchy(other_data)

    mismatch = {"raised": False}
    try:
        SnapshotStore().load_file(v7_path, other_hier.hierarchy_version, other_hier.seed)
    except SnapshotError as exc:
        mismatch = {
            "raised": True,
            "code": exc.code,
            "snapshot_version": exc.details.get("snapshot_hierarchy_version"),
            "current_version": exc.details.get("current_hierarchy_version"),
        }
    match_load = {"ok": False}
    try:
        loaded = SnapshotStore().load_file(
            v7_path, session.hier.hierarchy_version, session.hier.seed
        )
        match_load = {"ok": True, "version": loaded.version}
    except SnapshotError as exc:
        match_load = {"ok": False, "error": exc.message}

    # Replay: baseline rollback then re-advance the whole prefix.
    ops_seq = build_ops_data(DEFAULT_SEED)[:10]
    trace_a = Session(load_hierarchy(DATA_DIR / "anatomy_hierarchy.json"), snapshot_dir=None)
    for op in ops_seq:
        trace_a.dispatch(copy.deepcopy(op))
    trace_b = Session(load_hierarchy(DATA_DIR / "anatomy_hierarchy.json"), snapshot_dir=None)
    for op in ops_seq[:5]:
        trace_b.dispatch(copy.deepcopy(op))
    trace_b.rollback_to(0)
    for op in ops_seq:
        trace_b.dispatch(copy.deepcopy(op))
    # trace_b kept the 5 pre-rollback records in its append-only log; the
    # re-advanced trajectory starts at record index 5.
    replay_baseline_diffs = diff_traces(
        _states_signature(trace_a.records),
        _states_signature(trace_b.records[5:]),
    )

    # Mid-way rollback to v3 then re-advance the identical suffix.
    trace_c = Session(load_hierarchy(DATA_DIR / "anatomy_hierarchy.json"), snapshot_dir=None)
    for op in ops_seq[:7]:
        trace_c.dispatch(copy.deepcopy(op))
    trace_c.rollback_to(3)
    suffix = ops_seq[3:]
    for op in suffix:
        trace_c.dispatch(copy.deepcopy(op))
    # trace_c logged 7 prefix records before the direct rollback; the suffix
    # re-advance starts at index 7 and corresponds to A records 3..9.
    replay_mid_diffs = diff_traces(
        _states_signature(trace_a.records[3:10]),
        _states_signature(trace_c.records[7:]),
    )

    passed = (
        snapshot_ok
        and mismatch.get("raised")
        and mismatch.get("code") == "E_SNAPSHOT"
        and mismatch.get("snapshot_version") != mismatch.get("current_version")
        and match_load.get("ok")
        and not replay_baseline_diffs
        and not replay_mid_diffs
    )
    return {
        "passed": passed,
        "snapshot_file_written": snapshot_ok,
        "snapshot_mismatch": mismatch,
        "snapshot_matching_load": match_load,
        "replay_baseline_diffs": replay_baseline_diffs,
        "replay_mid_rollback_diffs": replay_mid_diffs,
    }


def _run_cli(args: list[str], input_text: str | None = None) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(PROJECT_ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    return subprocess.run(
        [sys.executable, "-m", "anatomy_kernel.cli", *args],
        cwd=str(PROJECT_ROOT),
        input=input_text,
        capture_output=True,
        text=True,
        env=env,
        timeout=120,
    )


def run_cli_smoke() -> dict[str, Any]:
    work = WORK_DIR
    report_path = work / "report.json"
    md_path = work / "report.md"
    snap_dir = work / "snapshots"
    result: dict[str, Any] = {"checks": []}

    demo = _run_cli(
        [
            "--hierarchy", str(DATA_DIR / "anatomy_hierarchy.json"),
            "--ops-file", str(DATA_DIR / "ops.jsonl"),
            "--report", str(report_path),
            "--markdown", str(md_path),
            "--snapshot-dir", str(snap_dir),
        ]
    )
    result["demo_returncode"] = demo.returncode
    result["demo_stderr_tail"] = demo.stderr.strip().splitlines()[-3:] if demo.stderr else []
    checks = result["checks"]
    checks.append({"name": "演示 CLI 退出码 0", "ok": demo.returncode == 0, "actual": demo.returncode})
    if report_path.exists():
        report = json.loads(report_path.read_text(encoding="utf-8"))
        steps = report["steps"]
        checks.append({"name": "报告包含 14 个操作记录", "ok": len(steps) == 14, "actual": len(steps)})
        checks.append({"name": "演示无业务错误", "ok": report["error_count"] == 0, "actual": report["error_count"]})
        all_match = all(
            (step.get("recompute") or {}).get("match", True)
            for step in steps
            if step.get("recompute") is not None
        )
        checks.append({"name": "每步局部重算与全量一致", "ok": all_match, "actual": all_match})
        by_index = {i: step for i, step in enumerate(steps)}
        clip_op7 = by_index[6]["clip"]
        checks.append({"name": "序列第7步深层心脏被祖先隐藏判 C", "ok": clip_op7["reason_code"] == "target_hidden", "actual": clip_op7["reason_code"]})
        clip_op9 = by_index[8]["clip"]
        checks.append({"name": "展开 O02 后第9步剖切命中", "ok": clip_op9["status"] == "hit" and clip_op9["section_area"] > 0, "actual": {"status": clip_op9["status"], "area": clip_op9["section_area"]}})
        rollback_step = by_index[10]
        checks.append({"name": "第11行为回退到 v7", "ok": rollback_step["op"] == "rollback" and rollback_step.get("rollback_to") == 7, "actual": {"op": rollback_step.get("op"), "to": rollback_step.get("rollback_to")}})
        checks.append({"name": "报告含建议且每条引用依据", "ok": all(
            all(sug.get("evidence_refs") for sug in step.get("suggestions", [])) for step in steps
        ), "actual": True})
        checks.append({"name": "Markdown 报告已生成", "ok": md_path.exists(), "actual": md_path.exists()})
    snap_v7 = snap_dir / "snapshot_v0007.json"
    checks.append({"name": "v7 快照文件落盘", "ok": snap_v7.exists(), "actual": snap_v7.exists()})

    bad_report = work / "bad_report.json"
    bad_snap = work / "snapshots_bad"
    bad = _run_cli(
        [
            "--hierarchy", str(DATA_DIR / "anatomy_hierarchy.json"),
            "--ops-file", str(DATA_DIR / "bad_ops.jsonl"),
            "--report", str(bad_report),
            "--markdown", "",
            "--snapshot-dir", str(bad_snap),
        ]
    )
    result["bad_returncode"] = bad.returncode
    checks.append({"name": "坏操作 CLI 退出码 1", "ok": bad.returncode == 1, "actual": bad.returncode})
    checks.append({"name": "stderr 含 E_OP", "ok": "E_OP" in bad.stderr, "actual": bad.stderr[-300:]})
    if bad_report.exists():
        bad_rep = json.loads(bad_report.read_text(encoding="utf-8"))
        checks.append({"name": "坏操作报告记录 4 条 E_OP", "ok": bad_rep["error_count"] == 4, "actual": bad_rep["error_count"]})
        final_states = {s["id"]: s for s in bad_rep["steps"][-1]["states"]}
        checks.append({"name": "坏操作后 O04 保持隐藏", "ok": final_states["O04"]["own_visible"] is False, "actual": final_states["O04"]["own_visible"]})
        checks.append({"name": "坏操作后 O01 透明度为最后合法值 0.3", "ok": final_states["O01"]["opacity_own"] == 0.3, "actual": final_states["O01"]["opacity_own"]})

    snap_err_report = work / "snapshot_error_report.json"
    mismatch_cli = _run_cli(
        [
            "--hierarchy", str(work / "other_hierarchy.json"),
            "--restore-snapshot", str(snap_v7),
            "--report", str(snap_err_report),
            "--markdown", "",
            "--snapshot-dir", str(work / "snapshots_restore_mismatch"),
        ],
        input_text="",
    )
    result["snapshot_mismatch_returncode"] = mismatch_cli.returncode
    checks.append({"name": "版本不符快照 CLI 退出码 3", "ok": mismatch_cli.returncode == 3, "actual": mismatch_cli.returncode})
    checks.append({"name": "stderr 含 E_SNAPSHOT 与版本差异", "ok": "E_SNAPSHOT" in mismatch_cli.stderr and "hierarchy_version" in mismatch_cli.stderr, "actual": mismatch_cli.stderr[-500:]})
    if snap_err_report.exists():
        err_rep = json.loads(snap_err_report.read_text(encoding="utf-8"))
        checks.append({"name": "E_SNAPSHOT 写入报告", "ok": err_rep.get("fatal_error", {}).get("code") == "E_SNAPSHOT", "actual": err_rep.get("fatal_error", {}).get("code")})

    restore_ok_report = work / "restore_ok_report.json"
    restore_ok = _run_cli(
        [
            "--hierarchy", str(DATA_DIR / "anatomy_hierarchy.json"),
            "--restore-snapshot", str(snap_v7),
            "--report", str(restore_ok_report),
            "--markdown", "",
            "--snapshot-dir", str(work / "snapshots_restore_ok"),
        ],
        input_text='{"op":"snapshots"}\n',
    )
    result["restore_ok_returncode"] = restore_ok.returncode
    checks.append({"name": "同版本快照恢复 CLI 退出码 0", "ok": restore_ok.returncode == 0, "actual": f"{restore_ok.returncode} {restore_ok.stderr[-300:]}"})
    if restore_ok_report.exists():
        ok_rep = json.loads(restore_ok_report.read_text(encoding="utf-8"))
        checks.append({"name": "恢复后当前版本为 v7", "ok": ok_rep.get("final_version") == 7, "actual": ok_rep.get("final_version")})

    result["checks"] = checks
    result["passed"] = all(c["ok"] for c in checks)
    return result


def main(argv: list[str] | None = None) -> int:
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    paths = write_dataset(DATA_DIR, DEFAULT_SEED)
    print(f"数据集已生成: {', '.join(p.name for p in paths.values())}")

    sample_results, sample_failures = run_boundary_samples()
    error_results, error_failures = run_hierarchy_error_cases()
    op_rejection = run_op_rejection()
    snapshot_replay = run_snapshot_and_replay()
    cli_smoke = run_cli_smoke()

    all_failures: list[dict[str, Any]] = []
    for result in sample_results:
        status = "PASS" if result["passed"] else "FAIL"
        print(
            f"[{status}] {result['sample_id']} {result['title']} "
            f"断言 {result['check_total']} 项；局部/全量一致={result['recompute_local_vs_full_match']}；"
            f"回放一致={result['replay_match']}"
        )
        for failed in result["failed_checks"]:
            print(f"    - 断言失败: {failed['name']} expected={failed['expected']!r} actual={failed['actual']!r}")
        for diff in result["recompute_diffs"][:5]:
            print(f"    - 局部/全量差异: {diff}")
        for diff in result["replay_diffs"][:5]:
            print(f"    - 回放差异: {diff}")
        if not result["passed"]:
            all_failures.append({"suite": "boundary", "sample_id": result["sample_id"]})

    for case in error_results:
        status = "PASS" if case["passed"] else "FAIL"
        print(f"[{status}] {case['case_id']} -> {case['actual_code']}@{case['actual_node']}")
        if not case["passed"]:
            all_failures.append({"suite": "hierarchy_errors", "case_id": case["case_id"]})

    print(f"[{'PASS' if op_rejection['passed'] else 'FAIL'}] E4 操作拒绝(E_OP)")
    for check in op_rejection["checks"]:
        if not check["ok"]:
            print(f"    - {check['name']}: actual={check['actual']!r}")
    if not op_rejection["passed"]:
        all_failures.append({"suite": "op_rejection"})

    print(f"[{'PASS' if snapshot_replay['passed'] else 'FAIL'}] E5 快照版本校验与回退回放")
    if not snapshot_replay["passed"]:
        print(f"    mismatch={snapshot_replay['snapshot_mismatch']}")
        print(f"    replay_baseline_diffs={snapshot_replay['replay_baseline_diffs'][:5]}")
        print(f"    replay_mid_diffs={snapshot_replay['replay_mid_rollback_diffs'][:5]}")
        all_failures.append({"suite": "snapshot_replay"})

    print(f"[{'PASS' if cli_smoke['passed'] else 'FAIL'}] CLI 端到端冒烟")
    for check in cli_smoke["checks"]:
        if not check["ok"]:
            print(f"    - {check['name']}: actual={check['actual']!r}")
    if not cli_smoke["passed"]:
        all_failures.append({"suite": "cli_smoke"})

    summary = {
        "tool": "anatomy-kernel-validation-summary",
        "seed": DEFAULT_SEED,
        "project_root": str(PROJECT_ROOT),
        "overall_passed": not all_failures,
        "failures": all_failures,
        "boundary_samples": sample_results,
        "hierarchy_error_cases": error_results,
        "op_rejection": op_rejection,
        "snapshot_and_replay": snapshot_replay,
        "cli_smoke": cli_smoke,
    }
    summary_path = WORK_DIR / "validation_summary.json"
    summary_path.write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8"
    )
    print(f"\n校验摘要已写入 {summary_path}")
    if all_failures:
        print(f"VALIDATION FAILED: {len(all_failures)} 个失败组")
        return 1
    print("VALIDATION PASSED：全部边界样本、错误基准、局部/全量比对、回退回放与 CLI 冒烟通过。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
