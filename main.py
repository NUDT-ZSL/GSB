#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from wind_bn.common import read_json, round_floats
from wind_bn.inference import BayesianNetwork, infer_blade_record
from wind_bn.persistence import verify_reload_consistency
from wind_bn.pipeline import load_latest_model, run_full_pipeline


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="风机叶片多源证据贝叶斯网络诊断管线"
    )
    parser.add_argument(
        "--config",
        default="config.json",
        help="配置文件路径（默认 config.json）",
    )
    parser.add_argument(
        "--output-dir",
        default=None,
        help="覆盖配置中的输出目录",
    )
    parser.add_argument(
        "--verify-reload",
        action="store_true",
        help="从磁盘重新加载模型和证据，逐样本复算并核对一致性",
    )
    parser.add_argument(
        "--show-blade",
        default=None,
        help="按叶片编号显示上一轮的后验和证据贡献",
    )
    parser.add_argument(
        "--reload-infer",
        action="store_true",
        help="与 --show-blade 配合，使用磁盘模型重新推断该叶片",
    )
    return parser


def _output_root(config: dict[str, Any], override: str | None) -> Path:
    return Path(override or config["runtime"]["output_dir"])


def _print_run_summary(result: dict[str, Any]) -> None:
    model = result["model"]
    selection = result["evaluation"]["selection_conclusion"]
    print("=" * 78)
    print("风机叶片多源证据贝叶斯诊断完成")
    print("=" * 78)
    print(
        f"模型版本: {model['model_version']} | "
        f"分箱: {model['selected_binning_bins']} | "
        f"平滑强度: {model['smoothing_strength']}"
    )
    print(
        "保留变量: "
        + ", ".join(model["retained_features"])
        + " | 剔除变量: "
        + (", ".join(model["removed_features"]) or "无")
    )
    print(
        "最终网络边数: "
        f"{len(model['structure']['edges'])} | "
        f"环检测: {'发现并处理' if model['structure']['cycle_detected'] else '未发现'}"
    )
    if model["structure"]["cycle_events"]:
        for event in model["structure"]["cycle_events"]:
            print(
                "  环序列: "
                + " -> ".join(event["cycle_nodes_sequence"])
                + " | 断边: "
                + " -> ".join(event["break_recommendation"]["remove_edge"])
            )
    smoothed_nodes = [
        node
        for node, log in model["learning"]["node_logs"].items()
        if log["corrected_parent_combination_count"] > 0
    ]
    print(
        "平滑修正节点数: "
        f"{len(smoothed_nodes)}/{len(model['nodes'])}"
    )
    print(
        f"候选配置: {selection['selected_configuration']['name']} | "
        f"BN 验证 Brier: {selection['bn_vs_logistic_baseline']['bn_macro_brier']:.6f} | "
        f"逻辑回归: {selection['bn_vs_logistic_baseline']['baseline_macro_brier']:.6f}"
    )
    print(
        "真值交叉核对: "
        f"{result['truth_crosscheck']['status']} | "
        f"重载复算: {result['verification']['status']} | "
        f"样本数: {result['verification']['samples_checked']}"
    )
    conflicts = [
        record
        for record in result["inference_results"]["blades"]
        if record["injected_conflict"]
    ]
    if conflicts:
        print("冲突样片示例:")
        for record in conflicts[:2]:
            damage = record["posterior"]["damage"]["positive_probability"]
            vibration = record["posterior"][
                "abnormal_vibration"
            ]["positive_probability"]
            print(
                f"  {record['blade_id']}: P(损伤)={damage:.4f}, "
                f"P(异常振动)={vibration:.4f}, 类型={record['conflict_type']}"
            )
            opposing = record["contributions"]["opposing_evidence"]["damage"]
            if opposing["detected"]:
                print(f"    抵消关系: {opposing['explanation']}")
    print(
        "结果目录: "
        + str(result["artifacts"]["run_directory"])
    )
    print(
        "可运行 `python3 main.py --verify-reload` 或 "
        "`python3 main.py --show-blade <叶片编号>` 回看。"
    )


def _print_blade(output_root: Path, blade_id: str, reload_infer: bool) -> int:
    loaded = load_latest_model(output_root)
    if not reload_infer:
        records = [
            record
            for record in loaded["inference_results"]["blades"]
            if record["blade_id"] == blade_id
        ]
        if not records:
            print(f"未找到叶片编号 {blade_id}", file=sys.stderr)
            return 2
        print(json.dumps(records[0], ensure_ascii=False, indent=2))
        return 0

    run_directory = loaded["run_directory"]
    config = read_json(run_directory / "config_snapshot.json")
    test_evidence = read_json(run_directory / "data" / "test_evidence.json")
    target = next(
        (
            record
            for record in test_evidence["records"]
            if record["blade_id"] == blade_id
        ),
        None,
    )
    if target is None:
        print(f"未找到叶片编号 {blade_id} 的持久化证据", file=sys.stderr)
        return 2
    network = BayesianNetwork(loaded["model"])
    feature_metadata = {
        item["name"]: item for item in config["data"]["features"]
    }
    record = infer_blade_record(
        network=network,
        blade_id=blade_id,
        sample_index=int(target["sample_index"]),
        evidence={
            key: int(value) for key, value in target["evidence_bins"].items()
        },
        raw_values=target["raw_features"],
        target_names=list(config["inference"]["query_nodes"]),
        feature_names=list(loaded["model"]["retained_features"]),
        feature_metadata=feature_metadata,
        inference_config=config["inference"],
        model_version=loaded["model"]["model_version"],
        injected_conflict=bool(target["injected_conflict"]),
        conflict_type=target["conflict_type"],
    )
    print(
        json.dumps(
            round_floats(record, int(config["runtime"]["float_decimals"])),
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def main() -> int:
    parser = _build_parser()
    args = parser.parse_args()
    config = read_json(args.config)
    output_root = _output_root(config, args.output_dir)
    if args.verify_reload:
        latest = read_json(output_root / "latest.json")
        run_directory = output_root / latest["run_directory"]
        verification = verify_reload_consistency(
            run_directory,
            float(config["persistence"]["verify_reload_tolerance"]),
        )
        print(json.dumps(verification, ensure_ascii=False, indent=2))
        return 0 if verification["status"] == "PASS" else 1
    if args.show_blade:
        return _print_blade(
            output_root, args.show_blade, args.reload_infer
        )

    result = run_full_pipeline(args.config)
    _print_run_summary(result)
    return (
        0
        if result["truth_crosscheck"]["status"] == "PASS"
        and result["verification"]["status"] == "PASS"
        else 1
    )


if __name__ == "__main__":
    raise SystemExit(main())
