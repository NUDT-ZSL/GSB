from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path
from typing import Any

from .build import build_bundle
from .compare import compare_bundles
from .sample_gen import generate_sample_dataset
from .util import ensure_dir, read_json, write_json
from .verify import verify_bundle


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="exhibit-pipeline",
        description="数字展馆统一时基、反交错、几何校正、分级打包与终端回验流水线",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate-samples", help="生成固定种子样本、真值与异常规格")
    generate.add_argument("--out", required=True, help="样本输出目录")
    generate.add_argument("--seed", type=int, default=20261130)

    build = subparsers.add_parser("build", help="构建时间线、分级码流、封装包与核验报告")
    build.add_argument("--config", required=True)
    build.add_argument("--out", required=True)
    build.add_argument("--reuse-from", default=None, help="按片段签名复用此包的字节一致产物")
    build.add_argument("--skip-verify", action="store_true")
    build.add_argument("--json", action="store_true", help="仅输出机器可读摘要")

    verify = subparsers.add_parser("verify", help="回读并核验已有播放包")
    verify.add_argument("--bundle", required=True)
    verify.add_argument("--json", action="store_true")

    compare = subparsers.add_parser("compare", help="逐阶段比较全量包与增量包")
    compare.add_argument("--left", required=True, help="全量重算包")
    compare.add_argument("--right", required=True, help="增量重算包")
    compare.add_argument("--report", default=None)
    compare.add_argument("--json", action="store_true")

    diagnose = subparsers.add_parser("diagnose", help="读取诊断清单并输出可定位摘要")
    diagnose.add_argument("--bundle", required=True)
    diagnose.add_argument("--json", action="store_true")

    demo = subparsers.add_parser("demo", help="一键生成样本并跑全量、增量与超预算异常链路")
    demo.add_argument("--out", default="artifacts/demo")
    demo.add_argument("--seed", type=int, default=20261130)
    demo.add_argument("--skip-stress", action="store_true")

    args = parser.parse_args(argv)
    if args.command == "generate-samples":
        result = generate_sample_dataset(args.out, seed=args.seed)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    if args.command == "build":
        result = build_bundle(
            args.config,
            args.out,
            reuse_from=args.reuse_from,
            run_verification=not args.skip_verify,
        )
        summary = {
            key: value for key, value in result.items() if key != "verification"
        }
        summary["verification_status"] = result.get("verification", {}).get("status")
        if args.json:
            print(json.dumps(summary, ensure_ascii=False, indent=2))
        else:
            print(f"bundle: {summary['bundle']}")
            print(f"stages: {summary['stages']}  terminals: {summary['terminals']}")
            print(f"verification: {summary['verification_status']}")
            print(f"manifest: {summary['manifest']}")
        return 0
    if args.command == "verify":
        result = verify_bundle(args.bundle, write=True)
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        else:
            print(f"status: {result['status']}")
            for terminal_id, terminal in result["terminals"].items():
                print(
                    f"{terminal_id}: {terminal['status']} "
                    f"segments={terminal['segments_pass']}/{terminal['segments']} "
                    f"program={terminal['program_decode_pass']} "
                    f"kbps={terminal['measured_segment_total_kbps']}/{terminal['budget_kbps']}"
                )
        return 0 if result["status"] == "pass" else 1
    if args.command == "compare":
        result = compare_bundles(args.left, args.right, args.report)
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        else:
            print(f"all_pass: {result['all_pass']}")
            print(f"video_and_audio_all_equal: {result['video_and_audio_all_equal']}")
            print(f"unaffected_byte_reuse_all_pass: {result['unaffected_byte_reuse_all_pass']}")
            print(f"stage_terminal_pairs: {result['stage_terminal_pairs']}")
        return 0 if result["all_pass"] else 1
    if args.command == "diagnose":
        path = Path(args.bundle) / "reports" / "diagnostics.json"
        payload = read_json(path) if path.exists() else {"diagnostics": []}
        diagnostics = payload.get("diagnostics", [])
        if args.json:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            print(f"diagnostics: {len(diagnostics)}")
            for item in diagnostics:
                locator = item.get("recompute_locator", {})
                print(
                    f"{item['diagnostic_id']} {item['severity']} {item['code']} "
                    f"stage={item['stage_id'] or '-'} terminal={item['terminal_id'] or '-'} "
                    f"table={locator.get('table', '-')}"
                )
        return 0
    if args.command == "demo":
        result = run_demo(Path(args.out), seed=args.seed, skip_stress=args.skip_stress)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result["status"] == "pass" else 1
    return 2


def run_demo(out_dir: Path, *, seed: int, skip_stress: bool) -> dict[str, Any]:
    out = ensure_dir(out_dir.resolve())
    sample_dir = out / "sample"
    bundles = ensure_dir(out / "bundles")
    full_dir = bundles / "full_original"
    revised_full_dir = bundles / "full_revised"
    revised_incremental_dir = bundles / "incremental_revised"
    stress_dir = bundles / "stress_over_budget"

    sample = generate_sample_dataset(sample_dir, seed=seed)
    full = build_bundle(sample["project"], full_dir, run_verification=True)
    revised = build_bundle(sample["revised_project"], revised_full_dir, run_verification=True)
    incremental = build_bundle(
        sample["revised_project"],
        revised_incremental_dir,
        reuse_from=full_dir,
        run_verification=True,
    )
    compare = compare_bundles(
        revised_full_dir,
        revised_incremental_dir,
        revised_incremental_dir / "reports" / "incremental_compare.json",
    )
    stress_result: dict[str, Any] | None = None
    stress_expected = False
    if not skip_stress:
        stress = build_bundle(
            sample["over_budget_project"],
            stress_dir,
            reuse_from=full_dir,
            run_verification=True,
        )
        diagnostics = read_json(stress_dir / "reports" / "diagnostics.json")["diagnostics"]
        codes = {item["code"] for item in diagnostics}
        stress_expected = (
            "TERM_BUDGET_INFEASIBLE" in codes
            and "TERMINAL_BUDGET_EXCEEDED" in codes
            and stress["verification"]["status"] == "fail"
        )
        stress_result = {
            "bundle": stress["bundle"],
            "verification_status": stress["verification"]["status"],
            "over_budget_diagnostic_present": stress_expected,
            "diagnostic_codes": sorted(codes),
        }

    normal_pass = (
        full["verification"]["status"] == "pass"
        and revised["verification"]["status"] == "pass"
        and incremental["verification"]["status"] == "pass"
        and compare["all_pass"]
        and (skip_stress or stress_expected)
    )
    summary = {
        "status": "pass" if normal_pass else "fail",
        "seed": seed,
        "sample": sample,
        "bundles": {
            "full_original": str(full_dir),
            "full_revised": str(revised_full_dir),
            "incremental_revised": str(revised_incremental_dir),
            "stress_over_budget": str(stress_dir) if not skip_stress else None,
        },
        "verification": {
            "full_original": full["verification"]["status"],
            "full_revised": revised["verification"]["status"],
            "incremental_revised": incremental["verification"]["status"],
        },
        "incremental_compare": {
            "all_pass": compare["all_pass"],
            "video_and_audio_all_equal": compare["video_and_audio_all_equal"],
            "unaffected_byte_reuse_all_pass": compare["unaffected_byte_reuse_all_pass"],
            "report": str(revised_incremental_dir / "reports" / "incremental_compare.json"),
        },
        "stress": stress_result,
    }
    write_json(out / "summary.json", summary)
    return summary


if __name__ == "__main__":
    raise SystemExit(main())

