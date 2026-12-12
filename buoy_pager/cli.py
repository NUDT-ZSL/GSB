from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from . import __version__
from .generator import SCALES, generate_dataset
from .pipeline import run_pipeline
from .trace import build_trace_bundle
from .verifier import verify_run
from .util import atomic_write_json, now_iso


def _print_json(value: Any) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2, default=str))


def cmd_generate(args: argparse.Namespace) -> int:
    manifest = generate_dataset(args.scale, args.out, args.seed)
    _print_json({
        "ok": True,
        "scale": manifest["scale"],
        "out": args.out or str(Path("data") / args.scale),
        "observation_files": manifest["observation_files"],
        "requests": manifest["config"]["requests"],
        "events": manifest["scenario"]["events"],
        "snapshot": manifest["snapshot"],
    })
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    summary = run_pipeline(
        args.input,
        args.output,
        profile=args.profile,
        snapshot_path=args.snapshot,
        clean=not args.keep,
        latency_probe=not args.no_latency,
    )
    verification = None
    if not args.no_verify:
        verification = verify_run(args.output, args.input)
        atomic_write_json(Path(args.output) / "verification.json", verification)
    payload = {
        "ok": bool(verification is None or verification.get("pass")),
        "version": __version__,
        "run_dir": args.output,
        "profile": summary["profile"],
        "status_counts": summary["status_counts"],
        "latency_ms": summary["latency"],
        "retention": summary["retention"],
        "resources": summary["resources"],
        "verification_pass": None if verification is None else verification.get("pass"),
        "problem_count": None if verification is None else verification.get("problem_count"),
    }
    _print_json(payload)
    if verification is not None and not verification.get("pass"):
        for problem in verification.get("problems", [])[:30]:
            print(f"ERROR: {problem}", file=sys.stderr)
        return 2
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    result = verify_run(args.run, args.input, reuse_truth=args.reuse_truth)
    _print_json(result)
    return 0 if result.get("pass") else 2


def cmd_trace(args: argparse.Namespace) -> int:
    bundle = build_trace_bundle(args.run, args.request, verify_digests=args.verify_digests)
    if args.output:
        target = Path(args.output)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(bundle, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")
        print(json.dumps({"ok": True, "request_id": args.request, "output": str(target)}, ensure_ascii=False))
    else:
        _print_json(bundle)
    return 0


def cmd_acceptance(args: argparse.Namespace) -> int:
    dataset = Path(args.dataset)
    if args.generate or not (dataset / "dataset_manifest.json").exists():
        generate_dataset(args.scale, dataset, args.seed)
    root = Path(args.output)
    root.mkdir(parents=True, exist_ok=True)
    profiles = args.profiles.split(",") if args.profiles else ["standard", "compact"]
    results: dict[str, Any] = {}
    all_pass = True
    for profile in profiles:
        run_dir = root / profile
        summary = run_pipeline(dataset, run_dir, profile=profile, clean=True, latency_probe=True)
        verification = verify_run(run_dir, dataset)
        results[profile] = {
            "run_summary": summary,
            "verification": {
                "pass": verification["pass"],
                "problem_count": verification["problem_count"],
                "problems": verification["problems"][:100],
                "checks": verification["checks"],
            },
        }
        all_pass = all_pass and verification["pass"]
    report = {
        "ok": all_pass,
        "scale": args.scale,
        "dataset": str(dataset),
        "generated_at": now_iso(),
        "profiles": results,
    }
    atomic_write_json(root / "acceptance.json", report)
    lines = ["# 浮标分页快照内核验收报告", "", f"- scale: `{args.scale}`", f"- dataset: `{dataset}`", f"- pass: **{all_pass}**", ""]
    for profile, result in results.items():
        summary = result["run_summary"]
        perf = result["verification"]["checks"]["performance"]
        content = result["verification"]["checks"]["content"]
        cursor = result["verification"]["checks"]["cursor_resend"]
        drops = result["verification"]["checks"]["drops"]
        abandon = result["verification"]["checks"]["abandonment_occupancy"]
        lines.extend([
            f"## {profile}",
            f"- correctness: pass={result['verification']['pass']} problems={result['verification']['problem_count']}",
            f"- records compared: {content['expected_records']}; mismatches={content['record_mismatches']}; missing={content['missing_records']}; duplicates={content['duplicate_records']}; null-missing errors={content['null_misclassified_missing']}",
            f"- cursor/resend pairs={cursor['disconnect_pairs']}; set problems={cursor['resend_set_problems']}; missing resends={cursor['resend_missing_shards']}; confirmed duplicates={cursor['duplicate_confirmed_resend_shards']}",
            f"- drops={drops['drop_count']}; unjustified={drops['unjustified_drops']}; missing reissue={drops['missing_reissue']}; digest mismatches={drops['digest_mismatches']}",
            f"- abandoned={abandon['abandoned_requests']}; count mismatches={abandon['count_mismatches']}; residual accounts={abandon['residual_abandoned_accounts']}; later affected={abandon['subsequent_requests_affected']}",
            f"- latency p95={perf['p95_ms']} ms (limit {perf['limit_p95_ms']}), p99={perf['p99_ms']} ms (limit {perf['limit_p99_ms']})",
            f"- peak RSS={perf['peak_rss_mib']} MiB (limit {perf['limit_rss_mib']}); retention ratio={perf['retention_ratio']} (limit {perf['limit_retention_ratio']})",
            "",
        ])
    (root / "report.md").write_text("\n".join(lines), encoding="utf-8")
    _print_json({"ok": all_pass, "output": str(root), "acceptance": str(root / "acceptance.json"), "report": str(root / "report.md")})
    return 0 if all_pass else 2


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python main.py", description="海洋浮标分页快照取用内核")
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command", required=True)

    generate = sub.add_parser("generate", help="生成确定性本地数据集与事件流")
    generate.add_argument("--scale", choices=sorted(SCALES), default="smoke")
    generate.add_argument("--out", type=Path, default=None)
    generate.add_argument("--seed", type=int, default=None)
    generate.set_defaults(func=cmd_generate)

    run = sub.add_parser("run", help="构建/打开快照、消费事件流并写出账目")
    run.add_argument("--input", required=True, type=Path)
    run.add_argument("--output", required=True, type=Path)
    run.add_argument("--profile", choices=["standard", "compact"], default="standard")
    run.add_argument("--snapshot", type=Path, default=None)
    run.add_argument("--keep", action="store_true", help="保留已有账目目录（默认清空运行产物）")
    run.add_argument("--no-latency", action="store_true")
    run.add_argument("--no-verify", action="store_true")
    run.set_defaults(func=cmd_run)

    verify = sub.add_parser("verify", help="从原始输入与运行账目独立复核")
    verify.add_argument("--run", required=True, type=Path)
    verify.add_argument("--input", type=Path, default=None)
    verify.add_argument("--reuse-truth", action="store_true", help="复用 verification/truth.sqlite3")
    verify.set_defaults(func=cmd_verify)

    trace = sub.add_parser("trace", help="只读查询某请求的片摘要与保留字节时序")
    trace.add_argument("--run", required=True, type=Path)
    trace.add_argument("--request", required=True)
    trace.add_argument("--output", type=Path, default=None)
    trace.add_argument("--verify-digests", action="store_true")
    trace.set_defaults(func=cmd_trace)

    acceptance = sub.add_parser("acceptance", help="生成数据并运行标准/紧凑两档验收")
    acceptance.add_argument("--scale", choices=sorted(SCALES), default="smoke")
    acceptance.add_argument("--dataset", type=Path, default=Path("data/acceptance"))
    acceptance.add_argument("--output", type=Path, default=Path("output/acceptance"))
    acceptance.add_argument("--profiles", default="standard,compact")
    acceptance.add_argument("--seed", type=int, default=None)
    acceptance.add_argument("--generate", action="store_true", help="即使清单存在也重新生成")
    acceptance.set_defaults(func=cmd_acceptance)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
