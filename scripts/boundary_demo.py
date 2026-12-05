"""三类边界样本注入的可重复验收脚本。

用法::

    python scripts/boundary_demo.py --root /tmp/molekernel-boundary --seed 20261206

脚本只通过样本文件与预算参数制造故障，不修改内核源码；每个场景都
重新生成独立工作区，并把拒绝、驻留与回退结论打印为规范 JSON。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from molekernel.generator import generate_workspace
from molekernel.injection import (
    copy_workspace,
    inject_budget_override,
    inject_hash_mismatch,
    inject_shape_mismatch,
)
from molekernel.pipeline import run_pipeline
from molekernel.validation import validate_workspace


def _route_map(result: dict) -> dict[str, str]:
    return {
        route["declared_version"]: route["selected_version"]
        for route in result["routing"]["routes"]
    }


def boundary_report(root: Path, seed: int) -> dict:
    base = root / "base"
    generate_workspace(base, seed=seed)
    conclusions: list[dict] = []

    # 1) 哈希不符：2.1.0 分片静默损坏，回退到父版本 2.0.0。
    hash_ws = copy_workspace(base, root / "hash_mismatch")
    injection = inject_hash_mismatch(hash_ws, "2.1.0", 1)
    report = validate_workspace(hash_ws)
    result = run_pipeline(hash_ws, root / "records_hash")
    hash_routes = _route_map(result)
    conclusions.append(
        {
            "scenario": "hash_mismatch",
            "injection": injection,
            "rejected_version": "2.1.0",
            "unloadable": report["unloadable_versions"],
            "corrupt_types": [
                item["mismatch_type"] for item in report["corrupt_shards"]
            ],
            "fallback_target": hash_routes["2.1.0"],
            "passed": (
                "2.1.0" in report["unloadable_versions"]
                and hash_routes["2.1.0"] == "2.0.0"
            ),
        }
    )

    # 2) 形状/配置不符：2.0.0 配置层维度被改写，回退链落到 1.4.0。
    shape_ws = copy_workspace(base, root / "shape_mismatch")
    injection = inject_shape_mismatch(shape_ws, "2.0.0", 0)
    report = validate_workspace(shape_ws)
    result = run_pipeline(shape_ws, root / "records_shape")
    shape_routes = _route_map(result)
    conclusions.append(
        {
            "scenario": "shape_mismatch",
            "injection": injection,
            "rejected_version": "2.0.0",
            "unloadable": report["unloadable_versions"],
            "corrupt_types": [
                item["mismatch_type"] for item in report["corrupt_shards"]
            ],
            "fallback_target": shape_routes["2.0.0"],
            "passed": (
                "2.0.0" in report["unloadable_versions"]
                and shape_routes["2.0.0"] == "1.4.0"
            ),
        }
    )

    # 3) 显存超预算：压到 1.4.0 无法驻留，但 1.0.0 仍可驻留并承接回退。
    budget_ws = copy_workspace(base, root / "budget_exceeded")
    sizes = validate_workspace(budget_ws)["version_sizes_bytes"]
    injected_budget = sizes["1.4.0"] + sizes["1.0.0"] - 1
    injection = inject_budget_override(budget_ws, injected_budget)
    result = run_pipeline(budget_ws, root / "records_budget")
    budget_routes = _route_map(result)
    non_resident = {
        item["version"]
        for item in result["residency_plan"]["non_resident_versions"]
    }
    conclusions.append(
        {
            "scenario": "budget_exceeded",
            "injection": injection,
            "non_resident_versions": sorted(non_resident),
            "resident_versions": result["summary"]["resident_versions"],
            "fallback_target": budget_routes["1.4.0"],
            "passed": (
                "1.4.0" in non_resident
                and "1.0.0" in result["summary"]["resident_versions"]
                and budget_routes["1.4.0"] == "1.0.0"
            ),
        }
    )

    return {
        "seed": seed,
        "all_passed": all(item["passed"] for item in conclusions),
        "conclusions": conclusions,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="三类边界样本注入验收")
    parser.add_argument("--root", default="/tmp/molekernel-boundary")
    parser.add_argument("--seed", type=int, default=20261206)
    args = parser.parse_args()
    report = boundary_report(Path(args.root), args.seed)
    print(json.dumps(report, sort_keys=True, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
