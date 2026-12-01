"""Command-line entry points for generation, processing and replay review."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .constants import (
    DEFAULT_APPEARANCE_MIN_SCORE,
    DEFAULT_MIN_RECOMMENDATIONS,
    DEFAULT_TEXT_MIN_SCORE,
    FIXED_SEED,
)
from .data import (
    load_catalog,
    load_relevance_samples,
    load_snapshot,
    load_work_orders,
)
from .errors import BusinessError
from .sample_generator import generate_samples
from .service import _safe_filename, process_batch, process_work_order, save_batch_results


def _print_json(payload: Any) -> None:
    print(
        json.dumps(
            payload,
            ensure_ascii=False,
            sort_keys=True,
            indent=2,
        )
    )


def _add_data_options(parser: argparse.ArgumentParser, default_dir: str = "data") -> None:
    parser.add_argument(
        "--catalog",
        default=str(Path(default_dir) / "catalog.json"),
        help="图册 JSON 路径",
    )
    parser.add_argument(
        "--snapshot",
        default=str(Path(default_dir) / "adaptation_snapshot_v1.json"),
        help="适配关系表快照 JSON 路径",
    )


def _add_recall_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--limit", type=int, default=None, help="单路召回截断数")
    parser.add_argument(
        "--appearance-min-score",
        type=float,
        default=DEFAULT_APPEARANCE_MIN_SCORE,
    )
    parser.add_argument(
        "--text-min-score",
        type=float,
        default=DEFAULT_TEXT_MIN_SCORE,
    )
    parser.add_argument(
        "--min-recommendations",
        type=int,
        default=DEFAULT_MIN_RECOMMENDATIONS,
    )


def _recall_kwargs(args: argparse.Namespace) -> dict[str, Any]:
    return {
        "limit": args.limit,
        "appearance_min_score": args.appearance_min_score,
        "text_min_score": args.text_min_score,
        "min_recommendations": args.min_recommendations,
    }


def _read_json(path: str | Path) -> Any:
    with Path(path).open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _load_batch(path: Path) -> dict[str, Any]:
    payload = _read_json(path)
    if not isinstance(payload, dict) or "orders" not in payload:
        raise BusinessError(
            "E_SCHEMA",
            f"结果批次文件格式不合法：{path}",
        )
    return payload


def _cmd_generate(args: argparse.Namespace) -> int:
    manifest = generate_samples(args.output_dir, seed=args.seed)
    _print_json(manifest)
    return 0


def _cmd_process(args: argparse.Namespace) -> int:
    catalog = load_catalog(args.catalog)
    snapshot = load_snapshot(args.snapshot, catalog)
    orders = load_work_orders(args.orders)
    results = process_batch(orders, catalog, snapshot, **_recall_kwargs(args))
    output_dir = (
        Path(args.output_dir)
        if args.output_dir
        else Path("data/results") / _safe_filename(str(snapshot["snapshot_version"]))
    )
    replay_check = None
    if args.verify_replay and (output_dir / "batch.json").exists():
        previous = _load_batch(output_dir / "batch.json")
        replay_check = {
            "identical": previous.get("orders") == results,
            "field_by_field_identical": previous.get("orders") == results,
            "previous_snapshot_version": previous.get("snapshot", {}).get("version"),
            "current_snapshot_version": snapshot["snapshot_version"],
        }
    saved = save_batch_results(results, output_dir, snapshot)
    if replay_check is not None:
        saved["replay"] = replay_check
    _print_json(saved)
    return 0


def _cmd_run(args: argparse.Namespace) -> int:
    catalog = load_catalog(args.catalog)
    snapshot = load_snapshot(args.snapshot, catalog)
    if args.order_file:
        order_payload = _read_json(args.order_file)
        if isinstance(order_payload, dict) and "orders" in order_payload:
            order = order_payload["orders"][0]
            if not isinstance(order, dict):
                raise BusinessError("E_SCHEMA", "工单文件中的首个工单不是对象")
        elif isinstance(order_payload, dict):
            order = order_payload
        else:
            raise BusinessError("E_SCHEMA", "工单文件必须是对象或包含 orders 数组")
    else:
        order = {
            "order_id": args.order_id,
            "description": args.description,
        }
        if args.appearance_file:
            appearance = _read_json(args.appearance_file)
            if isinstance(appearance, dict) and "query_appearance" in appearance:
                appearance = appearance["query_appearance"]
            order["query_appearance"] = appearance
    if args.version_constraint:
        order["version_constraint"] = args.version_constraint
    result = process_work_order(order, catalog, snapshot, **_recall_kwargs(args))
    if args.output:
        Path(args.output).parent.mkdir(parents=True, exist_ok=True)
        Path(args.output).write_text(
            json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
            encoding="utf-8",
        )
    _print_json(result)
    return 0 if result.get("ok") else 2


def _cmd_replay(args: argparse.Namespace) -> int:
    catalog = load_catalog(args.catalog)
    snapshot = load_snapshot(args.snapshot, catalog)
    orders = load_work_orders(args.orders)
    results = process_batch(orders, catalog, snapshot, **_recall_kwargs(args))
    results_dir = (
        Path(args.results_dir)
        if args.results_dir
        else Path("data/results") / _safe_filename(str(snapshot["snapshot_version"]))
    )
    previous = _load_batch(results_dir / "batch.json")
    identical = previous.get("orders") == results
    _print_json(
        {
            "ok": True,
            "identical": identical,
            "field_by_field_identical": identical,
            "snapshot_version": snapshot["snapshot_version"],
            "previous_snapshot_version": previous.get("snapshot", {}).get("version"),
            "order_count": len(results),
        }
    )
    return 0 if identical else 1


def _cmd_review(args: argparse.Namespace) -> int:
    result_path = Path(args.results_dir) / f"{_safe_filename(args.order_id)}.json"
    if not result_path.exists():
        raise BusinessError(
            "E_QUERY",
            f"未找到绑定该快照的工单结果：{result_path}",
            missing=["order_id"],
        )
    _print_json(_read_json(result_path))
    return 0


def _evaluate_sample(result: dict[str, Any], sample: dict[str, Any]) -> list[str]:
    expected = sample["expected"]
    failures: list[str] = []
    if "error_code" in expected:
        actual_code = result.get("error", {}).get("code")
        if actual_code != expected["error_code"]:
            failures.append(f"error_code: 期望 {expected['error_code']}，实际 {actual_code}")
        if expected.get("missing"):
            actual_missing = result.get("error", {}).get("missing", [])
            if actual_missing != expected["missing"]:
                failures.append(
                    f"missing: 期望 {expected['missing']}，实际 {actual_missing}"
                )
        return failures

    if not result.get("ok"):
        failures.append(f"工单处理失败：{result.get('error')}")
        return failures
    coverage = result.get("coverage", {})
    if "coverage_status" in expected and coverage.get("status") != expected["coverage_status"]:
        failures.append(
            f"coverage_status: 期望 {expected['coverage_status']}，"
            f"实际 {coverage.get('status')}"
        )
    if expected.get("expect_recalled") is False:
        route_ids = {
            item["accessory_id"]
            for route_name in ("appearance", "text")
            for item in result.get("recall", {}).get(route_name, [])
        }
        unexpected = sorted(set(sample.get("relevant_accessory_ids", [])) & route_ids)
        if unexpected:
            failures.append(f"本应漏召但被召回：{unexpected}")
    else:
        merged_ids = {
            item["accessory_id"] for item in result.get("recall", {}).get("merged", [])
        }
        missing_relevant = sorted(
            set(sample.get("relevant_accessory_ids", [])) - merged_ids
        )
        if missing_relevant:
            failures.append(f"相关配件未召回：{missing_relevant}")

    candidate_map = {
        item["accessory_id"]: item for item in result.get("candidates", [])
    }
    for accessory_id, chain_status in expected.get("expected_chain_status", {}).items():
        candidate = candidate_map.get(accessory_id)
        if candidate is None:
            failures.append(f"未召回待核对断链配件：{accessory_id}")
            continue
        actual = candidate.get("validation", {}).get("chain_status")
        if actual != chain_status:
            failures.append(
                f"{accessory_id} chain_status: 期望 {chain_status}，实际 {actual}"
            )
    conflict_ids = expected.get("expected_conflict_record_ids")
    if conflict_ids:
        conflict_candidates = [
            candidate
            for candidate in candidate_map.values()
            if candidate.get("validation", {}).get("chain_status") == "reference_conflict"
        ]
        if not conflict_candidates:
            failures.append("未召回多重引用冲突候选")
        else:
            actual_ids = [
                item["relation_id"]
                for item in conflict_candidates[0]["validation"].get("evidence", [])
            ]
            if actual_ids != conflict_ids:
                failures.append(
                    f"冲突证据记录: 期望 {conflict_ids}，实际 {actual_ids}"
                )
    if expected.get("complete_before_broken"):
        seen_broken = False
        for candidate in result.get("candidates", []):
            is_complete = candidate.get("validation", {}).get("is_complete")
            if not is_complete:
                seen_broken = True
            elif seen_broken:
                failures.append("排序错误：完整链候选出现在断链候选之后")
                break
    expected_first = expected.get("expected_first_complete_accessory_id")
    if expected_first:
        complete = [
            item for item in result.get("candidates", [])
            if item.get("validation", {}).get("is_complete")
        ]
        if not complete or complete[0]["accessory_id"] != expected_first:
            failures.append(
                f"首个完整链: 期望 {expected_first}，"
                f"实际 {complete[0]['accessory_id'] if complete else None}"
            )
    for accessory_id in expected.get("expect_dual_route_for", []):
        merged = {
            item["accessory_id"]: item
            for item in result.get("recall", {}).get("merged", [])
        }.get(accessory_id)
        if merged is None or not merged.get("dual_route"):
            failures.append(f"{accessory_id} 未被两路同时召回")
    return failures


def _cmd_verify_labels(args: argparse.Namespace) -> int:
    catalog = load_catalog(args.catalog)
    snapshot = load_snapshot(args.snapshot, catalog)
    orders = load_work_orders(args.orders)
    samples = load_relevance_samples(args.relevance_samples)
    results = process_batch(orders, catalog, snapshot, **_recall_kwargs(args))
    result_map = {item["order_id"]: item for item in results}
    checks: list[dict[str, Any]] = []
    for sample in samples:
        result = result_map.get(sample["order_id"])
        if result is None:
            failures = [f"未找到工单结果：{sample['order_id']}"]
        else:
            failures = _evaluate_sample(result, sample)
        checks.append(
            {
                "sample_id": sample["sample_id"],
                "order_id": sample["order_id"],
                "passed": not failures,
                "failures": failures,
            }
        )
    all_passed = all(item["passed"] for item in checks)
    _print_json(
        {
            "ok": all_passed,
            "sample_count": len(checks),
            "passed_count": sum(1 for item in checks if item["passed"]),
            "checks": checks,
            "snapshot_version": snapshot["snapshot_version"],
        }
    )
    return 0 if all_passed else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="gearbox-retrieval",
        description="离线减速机端盖双路召回与适配链核验服务",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate", help="生成确定性样本与快照")
    generate.add_argument("--output-dir", default="data")
    generate.add_argument("--seed", type=int, default=FIXED_SEED)
    generate.set_defaults(func=_cmd_generate)

    for name in ("process", "batch"):
        process = subparsers.add_parser(name, help="批量处理工单")
        process.add_argument("--orders", default="data/work_orders.json")
        _add_data_options(process)
        process.add_argument(
            "--output-dir",
            default=None,
            help="默认写入 data/results/<snapshot_version>",
        )
        process.add_argument("--verify-replay", action="store_true")
        _add_recall_options(process)
        process.set_defaults(func=_cmd_process)

    for name in ("run", "query"):
        run = subparsers.add_parser(name, help="处理单张工单")
        run.add_argument("--order-id", default="SINGLE-001")
        run.add_argument("--description")
        run.add_argument("--order-file")
        run.add_argument("--appearance-file")
        run.add_argument("--version-constraint")
        run.add_argument("--output")
        _add_data_options(run)
        _add_recall_options(run)
        run.set_defaults(func=_cmd_run)

    replay = subparsers.add_parser("replay", help="同一快照逐字段复核重跑")
    replay.add_argument("--orders", default="data/work_orders.json")
    replay.add_argument(
        "--results-dir",
        default=None,
        help="默认读取 data/results/<snapshot_version>",
    )
    _add_data_options(replay)
    _add_recall_options(replay)
    replay.set_defaults(func=_cmd_replay)

    review = subparsers.add_parser("review", help="回看绑定快照的旧工单结果")
    review.add_argument("--order-id", required=True)
    review.add_argument("--results-dir", default="data/results/v1")
    review.set_defaults(func=_cmd_review)

    verify = subparsers.add_parser("verify-labels", help="用人工相关性样本核对结果")
    verify.add_argument("--orders", default="data/work_orders.json")
    verify.add_argument(
        "--relevance-samples",
        default="data/relevance_samples.json",
    )
    _add_data_options(verify)
    _add_recall_options(verify)
    verify.set_defaults(func=_cmd_verify_labels)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if getattr(args, "command", None) in ("run", "query") and not (
        args.description or args.order_file
    ):
        parser.error("run/query 必须提供 --description 或 --order-file")
    try:
        return int(args.func(args))
    except BusinessError as exc:
        _print_json(exc.to_dict())
        return 2


if __name__ == "__main__":
    sys.exit(main())
