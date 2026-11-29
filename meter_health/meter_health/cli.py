"""命令行入口：样本生成、全量评估、增量重算、确定性自检。"""
from __future__ import annotations

import hashlib
import os
import sys
from dataclasses import asdict
from typing import Any

from . import pipeline, sample
from .common import read_json, stable_hash, write_json
from .model import (
    Adjustment,
    CollectionTask,
    HealthSample,
    MeterPoint,
    Policy,
    RawRecord,
)
from .sample import SEED


def _policy_from_dict(data: dict[str, Any]) -> Policy:
    return Policy(
        version=data["version"],
        allowed_gap_ticks={int(key): value for key, value in data["allowed_gap_ticks"].items()},
        grade_degrade_permille=data["grade_degrade_permille"],
        grade_interrupt_permille=data["grade_interrupt_permille"],
        unhealthy_score_max=data["unhealthy_score_max"],
        recall_max_retries=data["recall_max_retries"],
        recall_base_success_permille=data["recall_base_success_permille"],
        recall_retry_gain_permille=data["recall_retry_gain_permille"],
        bypass_switch_score_permille=data["bypass_switch_score_permille"],
        bypass_cost=data["bypass_cost"],
        recall_cost_per_retry=data["recall_cost_per_retry"],
        degrade_tier_drop_allowance={
            int(key): value
            for key, value in data["degrade_tier_drop_allowance"].items()
        },
        degrade_default_tier=data["degrade_default_tier"],
        degrade_cost=data["degrade_cost"],
        service_value={int(key): value for key, value in data["service_value"].items()},
        edges=tuple(dict(edge) for edge in data.get("edges", [])),
    )


def _serialize_inputs(bundle: dict[str, Any]) -> dict[str, Any]:
    return {
        "seed": bundle["seed"],
        "horizon": bundle["horizon"],
        "meters": [asdict(meter) for meter in bundle["meters"]],
        "records": [asdict(record) for record in bundle["records"]],
        "tasks": [asdict(task) for task in bundle["tasks"]],
        "health": [asdict(item) for item in bundle["health"]],
        "policy_v1": bundle["policy_v1"].to_dict(),
        "policy_v2": bundle["policy_v2"].to_dict(),
        "adjustment": asdict(bundle["adjustment"]),
        "annotations": bundle["annotations"],
    }


def _load_inputs(out_dir: str) -> dict[str, Any]:
    data = read_json(os.path.join(out_dir, "inputs", "sample_bundle.json"))
    meters = [MeterPoint(**item) for item in data["meters"]]
    records = [RawRecord(**item) for item in data["records"]]
    tasks = [
        CollectionTask(task_id=item["task_id"], meter_ids=tuple(item["meter_ids"]))
        for item in data["tasks"]
    ]
    health = [HealthSample(**item) for item in data["health"]]
    adjustment_data = data["adjustment"]
    adjustment = Adjustment(
        from_version=adjustment_data["from_version"],
        to_version=adjustment_data["to_version"],
        changes=adjustment_data["changes"],
        reason=adjustment_data.get("reason", ""),
    )
    return {
        "seed": data["seed"],
        "horizon": data["horizon"],
        "meters": meters,
        "records": records,
        "tasks": tasks,
        "health": health,
        "policy_v1": _policy_from_dict(data["policy_v1"]),
        "policy_v2": _policy_from_dict(data["policy_v2"]),
        "adjustment": adjustment,
    }


def cmd_generate(out_dir: str, seed: int = SEED) -> None:
    bundle = sample.generate(seed)
    inputs_dir = os.path.join(out_dir, "inputs")
    os.makedirs(inputs_dir, exist_ok=True)
    serialized = _serialize_inputs(bundle)
    write_json(os.path.join(inputs_dir, "sample_bundle.json"), serialized)
    write_json(
        os.path.join(inputs_dir, "ledger.json"),
        [asdict(meter) for meter in bundle["meters"]],
    )
    write_json(
        os.path.join(inputs_dir, "records.json"),
        [asdict(record) for record in bundle["records"]],
    )
    write_json(
        os.path.join(inputs_dir, "link_health.json"),
        [asdict(item) for item in bundle["health"]],
    )
    write_json(
        os.path.join(inputs_dir, "tasks.json"),
        [asdict(task) for task in bundle["tasks"]],
    )
    write_json(
        os.path.join(inputs_dir, "policy_v1.json"), bundle["policy_v1"].to_dict()
    )
    write_json(
        os.path.join(inputs_dir, "policy_v2.json"), bundle["policy_v2"].to_dict()
    )
    write_json(
        os.path.join(inputs_dir, "adjustment.json"), asdict(bundle["adjustment"])
    )
    print(f"[generate] 样本已写入 {inputs_dir}（seed={seed}）")


def cmd_evaluate(out_dir: str) -> None:
    bundle = _load_inputs(out_dir)
    for tag, policy in (("v1", bundle["policy_v1"]), ("v2", bundle["policy_v2"])):
        result = pipeline.evaluate_pipeline(
            bundle["meters"],
            bundle["records"],
            bundle["tasks"],
            bundle["health"],
            bundle["horizon"],
            policy,
        )
        target = os.path.join(out_dir, f"full_{tag}")
        os.makedirs(target, exist_ok=True)
        _write_result(target, result)
        print(f"[evaluate] 全量评估 {policy.version} 完成 -> {target}")


def cmd_incremental(out_dir: str) -> None:
    bundle = _load_inputs(out_dir)
    baseline = pipeline.evaluate_pipeline(
        bundle["meters"],
        bundle["records"],
        bundle["tasks"],
        bundle["health"],
        bundle["horizon"],
        bundle["policy_v1"],
    )
    report = pipeline.incremental_evaluate(
        bundle["meters"],
        bundle["records"],
        bundle["tasks"],
        bundle["health"],
        bundle["horizon"],
        bundle["policy_v1"],
        bundle["policy_v2"],
        bundle["adjustment"],
        baseline,
    )
    target = os.path.join(out_dir, "incremental_v1_to_v2")
    os.makedirs(target, exist_ok=True)
    write_json(os.path.join(target, "affected_scope.json"), report["scope"])
    write_json(os.path.join(target, "recompute_stats.json"), report["recompute_stats"])
    write_json(os.path.join(target, "diff_report.json"), report["diff_report"])
    write_json(os.path.join(target, "incremental_result.json"), report["incremental_result"])
    write_json(os.path.join(target, "full_reference.json"), report["full_result"])
    status = "一致" if report["diff_report"]["identical"] else "存在差异"
    print(f"[incremental] 增量重算完成，与全量结果逐点逐窗口{status} -> {target}")


def cmd_verify(out_dir: str) -> int:
    bundle = _load_inputs(out_dir)
    failures: list[str] = []

    v1 = pipeline.evaluate_pipeline(
        bundle["meters"],
        bundle["records"],
        bundle["tasks"],
        bundle["health"],
        bundle["horizon"],
        bundle["policy_v1"],
    )
    v2 = pipeline.evaluate_pipeline(
        bundle["meters"],
        bundle["records"],
        bundle["tasks"],
        bundle["health"],
        bundle["horizon"],
        bundle["policy_v2"],
    )
    if not v1["action_plan"]["coverage_check"]["all_covered_exactly_once"]:
        failures.append("V1 动作序列未恰好覆盖全部超限缺口")
    if not v2["action_plan"]["coverage_check"]["all_covered_exactly_once"]:
        failures.append("V2 动作序列未恰好覆盖全部超限缺口")
    if not v1["accounting"]["reconciliation"]["adds_up"]:
        failures.append("V1 账目不可由逐点明细加总")
    if not v2["accounting"]["reconciliation"]["adds_up"]:
        failures.append("V2 账目不可由逐点明细加总")

    incremental = pipeline.incremental_evaluate(
        bundle["meters"],
        bundle["records"],
        bundle["tasks"],
        bundle["health"],
        bundle["horizon"],
        bundle["policy_v1"],
        bundle["policy_v2"],
        bundle["adjustment"],
        v1,
    )
    if not incremental["diff_report"]["identical"]:
        failures.append("增量重算与全量结果不一致")

    snapshot_versions = {
        v1["accounting"]["snapshot"]["policy_version"],
        v2["accounting"]["snapshot"]["policy_version"],
    }
    if snapshot_versions != {"POLICY-V1", "POLICY-V2"}:
        failures.append("快照版本标识缺失或冲突")

    summary = {
        "passed": not failures,
        "failures": failures,
        "checks": {
            "v1_over_limit_gaps": v1["action_plan"]["coverage_check"]["over_limit_gap_count"],
            "v2_over_limit_gaps": v2["action_plan"]["coverage_check"]["over_limit_gap_count"],
            "v1_snapshot_id": v1["accounting"]["snapshot"]["snapshot_id"],
            "v2_snapshot_id": v2["accounting"]["snapshot"]["snapshot_id"],
            "incremental_identical": incremental["diff_report"]["identical"],
            "accounting_adds_up": v1["accounting"]["reconciliation"]["adds_up"]
            and v2["accounting"]["reconciliation"]["adds_up"],
        },
    }
    target = os.path.join(out_dir, "verification")
    os.makedirs(target, exist_ok=True)
    write_json(os.path.join(target, "verification_summary.json"), summary)
    print("[verify] 核验通过" if summary["passed"] else f"[verify] 核验失败: {failures}")
    return 0 if summary["passed"] else 1


def cmd_determinism(out_dir: str) -> int:
    """连续两次生成+全量评估，比对所有产物哈希是否一致。"""
    import tempfile

    hashes: list[dict[str, str]] = []
    for run_index in range(2):
        with tempfile.TemporaryDirectory(prefix=f"det{run_index}_") as tmp:
            cmd_generate(tmp, SEED)
            cmd_evaluate(tmp)
            cmd_incremental(tmp)
            run_hash = {}
            for root, _, files in os.walk(tmp):
                for name in sorted(files):
                    path = os.path.join(root, name)
                    with open(path, "rb") as fh:
                        run_hash[os.path.relpath(path, tmp)] = hashlib.sha256(
                            fh.read()
                        ).hexdigest()
            hashes.append(dict(sorted(run_hash.items())))
    identical = hashes[0] == hashes[1]
    target = os.path.join(out_dir, "verification")
    os.makedirs(target, exist_ok=True)
    write_json(
        os.path.join(target, "determinism_report.json"),
        {"identical": identical, "file_count": len(hashes[0]), "hashes": hashes[0]},
    )
    print("[determinism] 两次运行产物逐字节一致" if identical else "[determinism] 存在非确定性产物")
    return 0 if identical else 1


def _write_result(target: str, result: dict[str, Any]) -> None:
    write_json(os.path.join(target, "anomalies.json"), result["anomalies"])
    write_json(os.path.join(target, "normalized_model.json"), result["model"])
    write_json(os.path.join(target, "windows.json"), result["windows"])
    write_json(os.path.join(target, "gaps.json"), result["gaps"])
    write_json(os.path.join(target, "attributions.json"), result["attributions"])
    write_json(os.path.join(target, "action_plan.json"), result["action_plan"])
    write_json(os.path.join(target, "accounting.json"), result["accounting"])
    write_json(
        os.path.join(target, "result_manifest.json"),
        {
            "policy_version": result["policy_version"],
            "policy_hash": result["policy_hash"],
            "snapshot_id": result["accounting"]["snapshot"]["snapshot_id"],
            "artifact_hashes": {
                name: stable_hash(result[key])
                for name, key in (
                    ("windows", "windows"),
                    ("gaps", "gaps"),
                    ("attributions", "attributions"),
                    ("action_plan", "action_plan"),
                    ("accounting", "accounting"),
                )
            },
        },
    )


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    command = argv[0] if argv else "all"
    out_dir = os.environ.get("MH_OUT_DIR", os.path.join(os.getcwd(), "out"))
    seed = SEED
    if command == "generate":
        cmd_generate(out_dir, seed)
    elif command == "evaluate":
        cmd_evaluate(out_dir)
    elif command == "incremental":
        cmd_incremental(out_dir)
    elif command == "verify":
        return cmd_verify(out_dir)
    elif command == "determinism":
        return cmd_determinism(out_dir)
    elif command == "all":
        cmd_generate(out_dir, seed)
        cmd_evaluate(out_dir)
        cmd_incremental(out_dir)
        code = cmd_verify(out_dir)
        det_code = cmd_determinism(out_dir)
        return code or det_code
    else:
        print(f"未知命令: {command}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
