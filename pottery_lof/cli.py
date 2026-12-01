"""Command line interface for the pottery LOF screening kernel.

Examples (run from the repository root)::

    python -m pottery_lof.cli generate
    python -m pottery_lof.cli run \
        --features data/pottery_features.csv --params config/params_default.json
    python -m pottery_lof.cli stability \
        --features data/pottery_features.csv \
        --configs config/params_k3.json config/params_default.json \
                  config/params_k8.json config/params_group_fine.json
    python -m pottery_lof.cli annotate --batch pottery_features \
        --shard S0201 --review confirmed_different_type --reviewer liang
    python -m pottery_lof.cli readback --batch pottery_features --verify-repro
"""

from __future__ import annotations
import argparse
import json
import sys
from typing import Any

from .config import load_params
from .errors import Code, KernelError
from .generator import main as generate_main
from .persistence import BatchStore, annotate_review_state
from .pipeline import run_pipeline
from .stability import run_stability

REVIEW_CHOICES = [
    "confirmed_same_group_rare",
    "confirmed_different_type",
    "normal",
    "uncertain",
]

REVIEW_ZH = {
    "confirmed_same_group_rare": "确认同组稀有残片",
    "confirmed_different_type": "确认不同器型混入",
    "normal": "正常陶片",
    "uncertain": "待进一步核对",
}


def _print_json(payload: Any) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2))


def _cmd_generate(args: argparse.Namespace) -> int:
    return generate_main(["--out", args.out, "--ground-truth", args.ground_truth, "--seed", str(args.seed)])


def _print_run_report(result: dict[str, Any]) -> None:
    print("=" * 78)
    print(f"批次: {result['batch_name']}    参数快照: {result['snapshot_id']}    配置指纹: {result['config_fingerprint']}")
    print(f"配置: {result.get('config_name')} | k={result['params']['k']} | {result['grouping_description']}")
    counts = result["counts"]
    print(
        f"表内行数={counts['table_data_rows']}  入模={counts.get('accepted', counts['processed'])}  "
        f"完成LOF={counts['processed']}  跳过记录={counts['skipped']}"
        f"（输入校验 {counts.get('input_skipped', '?')} / 计算隔离 {counts.get('compute_isolated', '?')}）  "
        f"分组={counts['groups']}  稀疏组={counts['sparse_groups']}"
    )
    print(f"离群候选={counts['candidates']}（不同器型混入 {counts['mixed_candidates']} / 同组稀有 {counts['rare_candidates']}）")
    print("-" * 78)
    if result["skipped"]:
        print("跳过陶片：")
        for item in result["skipped"]:
            print(f"  - {item['raw_id']} (行 {item.get('line')}) [{item['code']}] {item['reason']}")
        print("-" * 78)

    print("候选清单（按稳健偏离度排序）：")
    if not result["candidates"]:
        print("  （无候选；稀疏组不参与排序）")
    for cand in result["candidates"]:
        basis = cand.get("classification_basis") or {}
        verdict = (cand.get("classification") or {}).get("verdict_zh", "未判定")
        dist_info = ""
        if basis:
            dist_info = (
                f" | 邻域异组占比={basis.get('cross_neighbor_ratio')} "
                f"最近异组={basis.get('nearest_cross_label_distance')} "
                f"最近同组={basis.get('nearest_same_label_distance')}"
            )
        review = cand.get("review")
        review_tag = ""
        if review:
            stale = " [旧配置依据!]" if review.get("stale_config") else ""
            review_tag = f" | 复核={REVIEW_ZH.get(review['review'], review['review'])}{stale}"
        print(
            f"  #{cand['rank']:<2} {cand['shard_id']} 组={cand['group']} "
            f"(n={cand['group_size']}) LOF={cand['lof']:.4f} z={cand['robust_z']:.2f} "
            f"判定={verdict}{dist_info}{review_tag}"
        )
        support = basis.get("supporting_neighbors", [])
        if support:
            support_text = ", ".join(
                f"{item['neighbor_id']}@{item['vessel_label']}:d={item['distance']:.3f}" for item in support[:6]
            )
            print(f"       支持邻居: {support_text}")

    stale = result.get("review", {}).get("stale_annotations", [])
    if stale:
        print("-" * 78)
        print("配置版本差异：以下人工标注依据的是旧配置（器型分组/k 等已变更），请勿当作当前依据：")
        for ann in stale:
            print(
                f"  ! {ann['shard_id']} 标注={ann['review']} 旧快照={ann.get('based_on_snapshot_id')} "
                f"旧指纹={ann.get('config_fingerprint')} -> 当前指纹={result['config_fingerprint']}"
            )

    print("-" * 78)
    print("持久化产物：")
    for key, path in result.get("artifacts", {}).items():
        print(f"  {key}: {path}")
    print(f"稳定性比对请运行: python -m pottery_lof.cli stability --features {result['feature_file']['path']} --configs <参数文件...>")
    print("=" * 78)


def _cmd_run(args: argparse.Namespace) -> int:
    params = load_params(args.params)
    output = run_pipeline(
        args.features,
        params,
        params_path=args.params,
        batch_name=args.batch_name,
        records_dir=args.records_dir,
        persist=not args.no_persist,
    )
    result = output.result
    if args.json:
        _print_json(result)
    else:
        _print_run_report(result)
    return 0


def _cmd_stability(args: argparse.Namespace) -> int:
    report = run_stability(
        args.features,
        args.configs,
        records_dir=args.records_dir or "records",
        batch_name=args.batch_name,
        persist=not args.no_persist,
    )
    if args.json:
        _print_json(report)
    else:
        print(report["conclusion"])
        print("-" * 78)
        print(f"稳定核心（全部配置入选）: {report['stable_all']}")
        for item in report["single_config"]:
            print(f"  单一配置出现: {item['shard_id']} <- [{item['only_in_config']}] rank={item['rank_in_config']}")
        if report.get("report_path"):
            print(f"稳定性报告已持久化: {report['report_path']}")
    return 0


def _cmd_annotate(args: argparse.Namespace) -> int:
    store = BatchStore(args.records_dir or "records")
    index = store.load_batch_index(args.batch)
    if index is None:
        raise KernelError(
            Code.BATCH_NOT_FOUND,
            f"批次 [{args.batch}] 不存在，请先运行 run 生成候选清单",
            {"batch_name": args.batch},
        )
    snapshot_id = args.snapshot or index.get("latest_snapshot")
    result, run_dir = store.load_run_result(args.batch, snapshot_id)
    known_ids = {ev["shard_id"] for ev in result.get("evidence", [])}
    known_ids.update(c["shard_id"] for c in result.get("candidates", []))
    if args.shard not in known_ids:
        raise KernelError(
            Code.SHARD_NOT_FOUND,
            f"陶片 [{args.shard}] 不在批次 [{args.batch}] 快照 [{snapshot_id}] 的筛查结果中",
            {"shard_id": args.shard, "snapshot_id": snapshot_id, "known_sample": sorted(known_ids)[:10]},
        )
    annotation = store.add_annotation(
        args.batch,
        args.shard,
        args.review,
        note=args.note or "",
        reviewer=args.reviewer or "",
        snapshot_id=result["snapshot_id"],
        config_fingerprint=result["config_fingerprint"],
    )
    print(
        f"已保存复核标注: 批次={args.batch} 陶片={args.shard} 结论={args.review} "
        f"依据快照={annotation['based_on_snapshot_id']} 指纹={annotation['config_fingerprint']}"
    )
    print(f"标注文件: {store.annotations_path(args.batch)}")
    return 0


def _core_projection(result: dict[str, Any]) -> dict[str, Any]:
    return {
        "snapshot_id": result.get("snapshot_id"),
        "candidates": [
            {
                "rank": c["rank"],
                "shard_id": c["shard_id"],
                "lof": c["lof"],
                "robust_z": c["robust_z"],
                "verdict": (c.get("classification") or {}).get("verdict"),
            }
            for c in result.get("candidates", [])
        ],
        "evidence": [
            {
                "shard_id": ev["shard_id"],
                "lof": ev["lof"],
                "lrd": ev["lrd"],
                "neighbors": [
                    [n["neighbor_id"], n["reach_distance"], n["density_ratio"]] for n in ev["neighbors"]
                ],
            }
            for ev in sorted(result.get("evidence", []), key=lambda e: e["shard_id"])
        ],
        "skipped": sorted(
            ({"raw_id": s["raw_id"], "code": s["code"]} for s in result.get("skipped", [])),
            key=lambda s: (s["code"], s["raw_id"]),
        ),
        "groups": [
            {
                "group": g["group"],
                "center": g["robust_center_lof"],
                "dispersion": g["robust_dispersion"],
                "candidate_count": g["candidate_count"],
                "sparse": g["sparse"],
            }
            for g in result.get("group_baselines", [])
        ],
    }


def _cmd_readback(args: argparse.Namespace) -> int:
    store = BatchStore(args.records_dir or "records")
    result, run_dir = store.load_run_result(args.batch, args.snapshot)
    annotations_doc = store.load_annotations(args.batch)
    review_state = annotate_review_state(result, annotations_doc, result["config_fingerprint"])

    if args.verify_repro:
        feature_path = result["feature_file"]["path"]
        from pathlib import Path

        if not Path(feature_path).exists():
            raise KernelError(
                Code.MISSING_COLUMN,
                f"回读复算需要原始特征表，但路径不存在: {feature_path}",
                {"feature_path": feature_path},
            )
        recomputed = run_pipeline(
            feature_path,
            result["params"],
            batch_name=args.batch,
            records_dir=store.records_dir,
            persist=False,
        ).result
        stored_proj = _core_projection(result)
        current_proj = _core_projection(recomputed)
        repro_match = json.dumps(stored_proj, ensure_ascii=False, sort_keys=True) == json.dumps(
            current_proj, ensure_ascii=False, sort_keys=True
        )
        verification = {
            "batch": args.batch,
            "snapshot_id": result["snapshot_id"],
            "reproducible_item_by_item": repro_match,
            "stored_candidate_ids": [c["shard_id"] for c in result["candidates"]],
            "recomputed_candidate_ids": [c["shard_id"] for c in recomputed["candidates"]],
        }
        if args.json:
            _print_json({"readback": result, "review": review_state, "verify": verification})
        else:
            print(f"回读批次 [{args.batch}] 快照 {result['snapshot_id']}（{result['generated_at']}）")
            print(f"逐项复现一致性: {'通过 (候选集合/排序/分数完全一致)' if repro_match else '不一致!'}")
        if not repro_match:
            return 4
        if not args.json:
            _print_readback_report(result, review_state)
        return 0

    if args.json:
        _print_json({"readback": result, "review": review_state})
    else:
        print(f"回读批次 [{args.batch}] 快照 {result['snapshot_id']}（生成于 {result['generated_at']}）")
        _print_readback_report(result, review_state)
    return 0


def _print_readback_report(result: dict[str, Any], review_state: dict[str, Any]) -> None:
    print(f"配置: {result.get('config_name')} | k={result['params']['k']} | {result['grouping_description']}")
    print("当时候选排序（持久化记录）：")
    for cand in result["candidates"]:
        verdict = (cand.get("classification") or {}).get("verdict_zh", "未判定")
        review = cand.get("review")
        review_tag = ""
        if review:
            stale = " [旧配置依据!]" if review.get("stale_config") else ""
            review_tag = f" | 复核={REVIEW_ZH.get(review['review'], review['review'])}{stale}"
        print(f"  #{cand['rank']:<2} {cand['shard_id']} LOF={cand['lof']:.4f} z={cand['robust_z']:.2f} 判定={verdict}{review_tag}")
    stale = review_state.get("stale_annotations", [])
    if stale:
        print("配置版本差异（旧配置依据的标注）：")
        for ann in stale:
            print(
                f"  ! {ann['shard_id']} 标注={ann['review']} 依据快照={ann.get('based_on_snapshot_id')} "
                f"指纹={ann.get('config_fingerprint')}，当前回读快照指纹={result['config_fingerprint']}"
            )
    else:
        print("无配置版本差异标注。")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pottery_lof",
        description="陶片 LOF 局部密度筛查内核（本机离线、可重复运行）",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_gen = sub.add_parser("generate", help="用固定种子生成陶片特征表与内嵌真值")
    p_gen.add_argument("--out", default="data/pottery_features.csv")
    p_gen.add_argument("--ground-truth", default="data/pottery_ground_truth.json")
    p_gen.add_argument("--seed", type=int, default=749)
    p_gen.set_defaults(func=_cmd_generate)

    p_run = sub.add_parser("run", help="按参数文件运行单次筛查")
    p_run.add_argument("--features", required=True, help="特征表 CSV 路径")
    p_run.add_argument("--params", required=True, help="参数文件 JSON 路径")
    p_run.add_argument("--batch-name", default=None, help="批次名（默认取特征表文件名）")
    p_run.add_argument("--records-dir", default="records", help="持久化记录目录")
    p_run.add_argument("--json", action="store_true", help="向 stdout 输出完整 JSON 结果")
    p_run.add_argument("--no-persist", action="store_true", help="只计算不落盘")
    p_run.set_defaults(func=_cmd_run)

    p_stab = sub.add_parser("stability", help="多 k 值/分组配置稳定性比对")
    p_stab.add_argument("--features", required=True)
    p_stab.add_argument("--configs", nargs="+", required=True, help="多个参数文件路径")
    p_stab.add_argument("--batch-name", default=None)
    p_stab.add_argument("--records-dir", default="records")
    p_stab.add_argument("--json", action="store_true")
    p_stab.add_argument("--no-persist", action="store_true")
    p_stab.set_defaults(func=_cmd_stability)

    p_ann = sub.add_parser("annotate", help="为陶片保存人工复核标注")
    p_ann.add_argument("--batch", required=True)
    p_ann.add_argument("--shard", required=True)
    p_ann.add_argument("--review", required=True, choices=REVIEW_CHOICES)
    p_ann.add_argument("--note", default="")
    p_ann.add_argument("--reviewer", default="")
    p_ann.add_argument("--snapshot", default=None, help="标注依据的快照 id（默认批次最新）")
    p_ann.add_argument("--records-dir", default="records")
    p_ann.set_defaults(func=_cmd_annotate)

    p_rb = sub.add_parser("readback", help="按批次回读候选清单、证据与复核状态")
    p_rb.add_argument("--batch", required=True)
    p_rb.add_argument("--snapshot", default=None)
    p_rb.add_argument("--records-dir", default="records")
    p_rb.add_argument("--json", action="store_true")
    p_rb.add_argument("--verify-repro", action="store_true", help="用快照参数重算并逐项比对")
    p_rb.set_defaults(func=_cmd_readback)

    return parser


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
            sys.stderr.reconfigure(encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args) or 0)
    except KernelError as exc:
        print(f"[业务错误 {exc.code}] {exc.message}", file=sys.stderr)
        if args and getattr(args, "json", False):
            _print_json({"error": exc.to_dict()})
        return 2
    except KeyboardInterrupt:
        print("已中断。", file=sys.stderr)
        return 130
    except Exception as exc:  # noqa: BLE001 - CLI top-level guard
        print(f"[内部错误] {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
