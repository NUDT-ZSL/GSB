from __future__ import annotations

import argparse
import json
import math
import os
import resource
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from .generator import generate_dataset
from .io import load_dataset
from .model import PlanResult
from .reporting import build_result, render_markdown, write_outputs
from .solver import evaluate_plan, recommend_common_plan, recommend_plan
from .validation import write_validation


def _peak_rss_mib() -> float:
    value = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    # Linux reports KiB.
    return float(value) / 1024.0


def _write_combined_report(path: Path, summary: dict[str, Any]) -> None:
    lines = [
        "# 夜间岩芯分片汇聚：两档验收摘要",
        "",
        f"- 公共推荐额度：**{summary.get('common_plan', {}).get('concurrency', 'n/a')}**",
        f"- 综合验收：**{'PASS' if summary.get('ok') else 'FAIL'}**",
        "",
        "| 数据档 | 推荐额度 | 1.5x | 基线完成率 | 基线等待 p95/最长 | 峰值 p95 | 耗时 | 峰值 RSS | 验收 |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---|",
    ]
    for scale in summary.get("scales", []):
        rec = scale.get("recommendation", {})
        base = scale.get("baseline", {})
        peak = scale.get("peak", {})
        res = scale.get("resources", {})
        lines.append(
            "| {name} | {c} | {c15} | {comp} | {p95}/{mx} | {pp95} | {elapsed:.2f}s | {rss:.1f} MiB | {ok} |".format(
                name=scale.get("dataset", ""),
                c=rec.get("concurrency", ""),
                c15=rec.get("concurrency_1_5x", ""),
                comp=f"{base.get('completion_ratio', 0):.4%}" if base else "n/a",
                p95=f"{base.get('wait_p95_s', 0):.2f}s" if base else "n/a",
                mx=f"{base.get('wait_max_s', 0):.2f}s" if base else "n/a",
                pp95=f"{peak.get('wait_p95_s', 0):.2f}s" if peak else "n/a",
                elapsed=float(res.get("elapsed_s", 0)),
                rss=float(res.get("peak_rss_mib", 0)),
                ok="PASS" if scale.get("acceptance", {}).get("ok") else "FAIL",
            )
        )
    lines += [
        "",
        "逐档明细见 `output/scale-*/report.md`、`buckets.csv`、`deadline_gaps.csv` 与 `plan_record.json`。",
        "",
    ]
    path.write_text("\n".join(lines), encoding="utf-8")


def _finalise(
    out_dir: Path,
    data,
    capacity,
    plan: PlanResult,
    t0: float,
    input_dir: Path,
) -> dict[str, Any]:
    elapsed = time.perf_counter() - t0
    rss = _peak_rss_mib()
    result = build_result(
        data,
        capacity,
        plan,
        elapsed_s=elapsed,
        peak_rss_mib=rss,
        input_dir=input_dir,
    )
    (out_dir / "result.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    plan_record_path = out_dir / "plan_record.json"
    plan_record = json.loads(plan_record_path.read_text(encoding="utf-8"))
    plan_record["resources"] = {
        "elapsed_s": round(elapsed, 3),
        "peak_rss_mib": round(rss, 3),
    }
    plan_record_path.write_text(
        json.dumps(plan_record, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (out_dir / "report.md").write_text(render_markdown(result), encoding="utf-8")
    validation = write_validation(out_dir)
    result = json.loads((out_dir / "result.json").read_text(encoding="utf-8"))
    (out_dir / "report.md").write_text(render_markdown(result), encoding="utf-8")
    return result


def run_dataset(
    input_dir: Path,
    out_dir: Path,
    *,
    concurrency: int | None = None,
    mutating: bool = True,
) -> dict[str, Any]:
    input_dir = Path(input_dir).resolve()
    out_dir = Path(out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    t0 = time.perf_counter()
    data, capacity, _discovered = load_dataset(input_dir)
    if concurrency is None:
        plan = recommend_plan(data, capacity)
    else:
        plan = evaluate_plan(data, capacity, int(concurrency))
    elapsed = time.perf_counter() - t0
    rss = _peak_rss_mib()
    if not mutating:
        result = build_result(
            data,
            capacity,
            plan,
            elapsed_s=elapsed,
            peak_rss_mib=rss,
            input_dir=input_dir,
        )
        return result
    write_outputs(
        out_dir,
        data,
        capacity,
        plan,
        elapsed_s=elapsed,
        peak_rss_mib=rss,
        input_dir=input_dir,
    )
    return _finalise(out_dir, data, capacity, plan, t0, input_dir)


def _discover_dataset_dirs(root: Path) -> list[Path]:
    root = Path(root)
    if (root / "manifest.json").is_file():
        return [root]
    direct_files = [p for p in root.iterdir() if p.is_file() and not p.name.startswith(".")]
    if any(
        p.suffix.lower() in {".csv", ".tsv", ".jsonl", ".ndjson", ".npz"}
        or any(word in p.name.lower() for word in ("shard", "fragment", "upload", "arrival"))
        for p in direct_files
    ):
        return [root]
    for p in direct_files:
        if p.suffix.lower() != ".json" or p.stat().st_size > 50_000_000:
            continue
        try:
            value = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        if isinstance(value, list) or (
            isinstance(value, dict)
            and any(key in value for key in ("shards", "fragments", "uploads", "records", "arrivals"))
        ):
            return [root]
    manifest_dirs: list[Path] = []
    for manifest in sorted(root.rglob("manifest.json")):
        try:
            rel_parts = manifest.relative_to(root).parts
        except ValueError:
            continue
        if any(part in {"output", "out", "__pycache__"} or part.startswith(".") for part in rel_parts):
            continue
        manifest_dirs.append(manifest.parent)
    if manifest_dirs:
        return sorted(set(manifest_dirs))
    candidates: list[Path] = []
    for child in sorted(root.iterdir()):
        if not child.is_dir() or child.name.startswith("."):
            continue
        if child.name in {"output", "out", "__pycache__"}:
            continue
        if (child / "manifest.json").is_file() or any(
            p.suffix.lower() in {".csv", ".jsonl", ".ndjson", ".json", ".txt", ".npz"}
            for p in child.iterdir()
            if p.is_file()
        ):
            candidates.append(child)
    if candidates:
        return candidates
    return [root]


def cmd_generate(args: argparse.Namespace) -> int:
    info = generate_dataset(
        Path(args.out),
        n_shards=args.shards,
        n_cores=args.cores,
        seed=args.seed,
        span_s=args.span_hours * 3600.0,
        retransmit_fraction=args.retransmit_fraction,
    )
    print(json.dumps(info, ensure_ascii=False, indent=2))
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    input_dir = Path(args.input)
    if input_dir.is_dir() and not (input_dir / "manifest.json").is_file():
        children = _discover_dataset_dirs(input_dir)
        if len(children) > 1:
            return cmd_run_all(args)
    result = run_dataset(
        input_dir,
        Path(args.out),
        concurrency=args.concurrency,
    )
    print(
        json.dumps(
            {
                "out": str(Path(args.out).resolve()),
                "acceptance": result["acceptance"],
                "recommendation": result["recommendation"],
                "resources": result["resources"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if result["acceptance"]["ok"] else 2


def cmd_run_all(args: argparse.Namespace) -> int:
    root = Path(args.input)
    out_root = Path(args.out)
    dirs = _discover_dataset_dirs(root)
    summaries = []
    main_path = Path(__file__).resolve().parents[1] / "main.py"
    for d in dirs:
        out = out_root / d.name
        cmd = [
            sys.executable,
            str(main_path),
            "run",
            "--input",
            str(d),
            "--out",
            str(out),
        ]
        if args.concurrency is not None:
            cmd.extend(["--concurrency", str(args.concurrency)])
        cp = subprocess.run(cmd, cwd=str(main_path.parent))
        if cp.returncode not in (0, 2):
            return cp.returncode
        result = json.loads((out / "result.json").read_text(encoding="utf-8"))
        summaries.append(
            {
                "dataset": d.name,
                "out": str(out),
                "recommendation": result["recommendation"],
                "acceptance": result["acceptance"],
                "resources": result["resources"],
                "baseline": {
                    key: result["scenarios"]["baseline_plan"][key]
                    for key in ("completion_ratio", "wait_p95_s", "wait_max_s")
                },
                "peak": {
                    key: result["scenarios"]["peak_1_5x_plan"][key]
                    for key in ("completion_ratio", "wait_p95_s", "wait_max_s")
                },
            }
        )
        print(f"[{d.name}] concurrency={result['recommendation']['concurrency']} "
              f"completion={result['scenarios']['baseline_plan']['completion_ratio']:.5f} "
              f"rss={result['resources']['peak_rss_mib']:.1f}MiB", file=sys.stderr)
    # Derive and record a common-entry plan from the per-dataset minima.
    common_ok = True
    if len(summaries) > 1:
        common_c = max(int(s["recommendation"]["concurrency"]) for s in summaries)
        cmd = [sys.executable, str(main_path), "run-common"]
        for d in dirs:
            cmd.extend(["--input", str(d)])
        cmd.extend(["--out", str(out_root), "--concurrency", str(common_c)])
        cp = subprocess.run(cmd, cwd=str(main_path.parent))
        if cp.returncode not in (0, 2):
            return cp.returncode
        combined = json.loads((out_root / "combined_plan.json").read_text(encoding="utf-8"))
        common_ok = bool(combined.get("ok"))
    ok = all(s["acceptance"]["ok"] for s in summaries) and common_ok
    combined_result = {
        "datasets": summaries,
        "scales": summaries,
        "common_plan": {"concurrency": max(
            (int(s["recommendation"]["concurrency"]) for s in summaries), default=0
        ), "ok": common_ok},
        "ok": ok,
    }
    (out_root / "result.json").write_text(
        json.dumps(combined_result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    _write_combined_report(out_root / "report.md", combined_result)
    print(json.dumps(combined_result, ensure_ascii=False, indent=2))
    return 0 if ok else 2


def cmd_run_common(args: argparse.Namespace) -> int:
    inputs = [Path(p) for p in args.input]
    datasets = []
    loaded = []
    t0 = time.perf_counter()
    for path in inputs:
        data, capacity, _ = load_dataset(path)
        loaded.append((path, data, capacity))
        datasets.append((data, capacity))
    if args.concurrency is not None:
        c = int(args.concurrency)
        results = [evaluate_plan(data, cap, c) for data, cap in datasets]
    else:
        c, results = recommend_common_plan(datasets)
    out_root = Path(args.out)
    out_root.mkdir(parents=True, exist_ok=True)
    entries = []
    for (path, data, capacity), result in zip(loaded, results):
        entries.append(
            {
                "dataset": path.name,
                "input_fingerprint": data.fingerprint,
                "conditions": result.plan_record["conditions"],
                "recommendation": result.plan_record["recommendation"],
                "scenarios": result.plan_record["scenarios"],
                "checks": result.checks,
                "capacity_margin": result.capacity_margin,
            }
        )
    elapsed = time.perf_counter() - t0
    combined = {
        "schema_version": "shardflow.combined/1.0",
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "common_recommended_concurrency": int(c),
        "common_concurrency_1_5x": int(math.ceil(c * 1.5)),
        "datasets": entries,
        "resources": {"elapsed_s": round(elapsed, 3), "peak_rss_mib": round(_peak_rss_mib(), 3)},
        "ok": all(r.checks["all_ok"] for r in results),
    }
    (out_root / "combined_plan.json").write_text(
        json.dumps(combined, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps({"common_recommended_concurrency": c, "ok": combined["ok"]}, indent=2))
    return 0 if combined["ok"] else 2


def cmd_demo(args: argparse.Namespace) -> int:
    root = Path(args.root).resolve()
    data_root = Path(args.data).resolve()
    out_root = Path(args.out).resolve()
    scales = [(args.scale_a, args.cores_a, "scale-200k"), (args.scale_b, args.cores_b, "scale-600k")]
    for n, cores, name in scales:
        target = data_root / name
        if args.force or not (target / "manifest.json").is_file():
            info = generate_dataset(target, n, cores, seed=args.seed)
            print(f"generated {target}: {info}", file=sys.stderr)
    results = []
    for n, cores, name in scales:
        out = out_root / name
        cp = subprocess.run(
            [
                sys.executable,
                str(root / "main.py"),
                "run",
                "--input",
                str(data_root / name),
                "--out",
                str(out),
            ],
            cwd=str(root),
        )
        if cp.returncode not in (0, 2):
            return cp.returncode
        result = json.loads((out / "result.json").read_text(encoding="utf-8"))
        results.append({"name": name, "out": out, "result": result})
    common_c = max(int(r["result"]["recommendation"]["concurrency"]) for r in results)
    cp = subprocess.run(
        [
            sys.executable,
            str(root / "main.py"),
            "run-common",
            *sum((["--input", str(data_root / r["name"])] for r in results), []),
            "--out",
            str(out_root),
            "--concurrency",
            str(common_c),
        ],
        cwd=str(root),
    )
    if cp.returncode != 0:
        return cp.returncode
    combined = json.loads((out_root / "combined_plan.json").read_text(encoding="utf-8"))
    summary = {
        "scales": [
            {
                "dataset": r["name"],
                "recommendation": r["result"]["recommendation"],
                "acceptance": r["result"]["acceptance"],
                "resources": r["result"]["resources"],
                "baseline": {
                    key: r["result"]["scenarios"]["baseline_plan"][key]
                    for key in ("completion_ratio", "wait_p95_s", "wait_max_s")
                },
                "peak": {
                    key: r["result"]["scenarios"]["peak_1_5x_plan"][key]
                    for key in ("completion_ratio", "wait_p95_s", "wait_max_s")
                },
            }
            for r in results
        ],
        "common_plan": {
            "concurrency": combined["common_recommended_concurrency"],
            "ok": combined["ok"],
        },
        "ok": all(r["result"]["acceptance"]["ok"] for r in results) and combined["ok"],
    }
    (out_root / "demo_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (out_root / "result.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    _write_combined_report(out_root / "report.md", summary)
    artifacts = root / "artifacts"
    if artifacts.is_dir():
        (artifacts / "acceptance_summary.json").write_text(
            json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        (artifacts / "result.json").write_text(
            json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        _write_combined_report(artifacts / "report.md", summary)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if summary["ok"] else 2


def cmd_validate(args: argparse.Namespace) -> int:
    path = Path(args.result)
    out_dir = path.parent if path.is_file() else path
    validation = write_validation(out_dir)
    print(json.dumps(validation, ensure_ascii=False, indent=2))
    return 0 if validation["ok"] else 2


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Offline night-ingest capacity evaluator for core-image shard archives"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    gen = sub.add_parser("generate", help="write a reproducible shard/capacity demo dataset")
    gen.add_argument("--out", required=True)
    gen.add_argument("--shards", type=int, default=200_000)
    gen.add_argument("--cores", type=int, default=300)
    gen.add_argument("--seed", type=int, default=20261212)
    gen.add_argument("--span-hours", type=float, default=10.0)
    gen.add_argument("--retransmit-fraction", type=float, default=0.08)
    gen.set_defaults(func=cmd_generate)

    run = sub.add_parser("run", help="evaluate one dataset")
    run.add_argument("--input", default=".")
    run.add_argument("--out", default="output")
    run.add_argument("--concurrency", type=int, default=None)
    run.set_defaults(func=cmd_run)

    run_all = sub.add_parser("run-all", help="evaluate every dataset under a root")
    run_all.add_argument("--input", default="data")
    run_all.add_argument("--out", default="output")
    run_all.add_argument("--concurrency", type=int, default=None)
    run_all.set_defaults(func=cmd_run_all)

    common = sub.add_parser("run-common", help="find one quota that passes multiple seasons")
    common.add_argument("--input", action="append", required=True)
    common.add_argument("--out", default="output")
    common.add_argument("--concurrency", type=int, default=None)
    common.set_defaults(func=cmd_run_common)

    demo = sub.add_parser("demo", help="generate and evaluate 200k and 600k scales")
    demo.add_argument("--root", default=".")
    demo.add_argument("--data", default="data")
    demo.add_argument("--out", default="output")
    demo.add_argument("--seed", type=int, default=20261212)
    demo.add_argument("--scale-a", type=int, default=200_000)
    demo.add_argument("--scale-b", type=int, default=600_000)
    demo.add_argument("--cores-a", type=int, default=300)
    demo.add_argument("--cores-b", type=int, default=500)
    demo.add_argument("--force", action="store_true")
    demo.set_defaults(func=cmd_demo)

    val = sub.add_parser("validate", help="recompute hard checks from written files")
    val.add_argument("--result", required=True)
    val.set_defaults(func=cmd_validate)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))
