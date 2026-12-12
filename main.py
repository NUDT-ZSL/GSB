#!/usr/bin/env python3
"""诗词吟诵读音裁定与字位核验内核 —— 命令行入口。

典型用法（离线、仅需 Python3 + NumPy）：
  python3 main.py generate --out data/demo --preset small
  python3 main.py run      --input data/demo --out artifacts/run
  python3 main.py check    --input data/demo --out artifacts/run
  python3 main.py demo                       # 一键 生成->核算->验收（小样本）
  python3 main.py review  --db artifacts/run/audit.sqlite3 --entry SHI-001
  python3 main.py history --db artifacts/run/audit.sqlite3 --entry SHI-001
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from recitecore.acceptance import run_acceptance
from recitecore.generate import generate_dataset, preset_entries
from recitecore.pipeline import run_pipeline
from recitecore.schema import discover_input_dir
from recitecore.store import AuditStore


def _print_json(obj) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def cmd_generate(a: argparse.Namespace) -> int:
    entries = a.entries if a.entries is not None else preset_entries(a.preset)
    manifest = generate_dataset(a.out, entries=entries, seed=a.seed, preset=a.preset)
    print(f"[generate] {a.out}: {manifest['entries']} entries, "
          f"{manifest['char_positions']} chars, {manifest['total_audio_hours']} h audio, "
          f"seed={manifest['seed']}")
    return 0


def cmd_run(a: argparse.Namespace) -> int:
    input_dir = a.input or str(discover_input_dir())
    out_dir = a.out or str(Path("artifacts") / f"run-{Path(input_dir).name}")
    summary = run_pipeline(input_dir, out_dir, batch_id=a.batch_id,
                           publish=a.publish, db_path=a.db)
    print(f"[run] batch={summary['batch_id']} entries={summary['entries']} "
          f"chars={summary['char_positions']} align={summary['alignment_coverage']:.4f} "
          f"mismatch={summary['mismatch_positions']} undecidable={summary['undecidable_positions']} "
          f"queue={summary['revision_queue_entries']} ({summary['revision_queue_ratio']:.3f}) "
          f"wall={summary['resource']['wall_s']}s rss={summary['resource']['peak_rss_mib']}MiB")
    print(f"[run] outputs -> {out_dir}")
    return 0


def cmd_check(a: argparse.Namespace) -> int:
    input_dir = a.input or str(discover_input_dir())
    out_dir = a.out or str(Path("artifacts") / f"run-{Path(input_dir).name}")
    report = run_acceptance(input_dir, out_dir, db_path=a.db)
    print("[check] " + ("PASS" if report["passes"] else "FAIL"))
    for k, v in report["checks"].items():
        print(f"  {'OK ' if v else 'XX '} {k}")
    m = report["metrics"]
    print(f"  M1 overall={m['m1']['overall']:.4f} subset_min={m['m1']['subset_min']:.4f} "
          f"conflict={m['m1']['conflict_rate']:.3f}")
    print(f"  M2 fp={m['m2']['fp_rate']:.4f}({m['m2']['false_positive']}/{m['m2']['predicted_mismatch']}) "
          f"fn={m['m2']['fn_rate']:.4f}({m['m2']['false_negative']}/{m['m2']['true_mismatch']})")
    print(f"  M3 reversals={len(m['m3']['reversals'])} queue={m['m3']['queue_size']}/"
          f"{m['m3']['entries']} ratio={m['m3']['queue_ratio']:.3f} baseless={len(m['m3']['queue_baseless'])}")
    print(f"  M4 coverage={m['m4']['coverage']:.4f} classes={m['m4']['boundary_class_rates']} "
          f"ledger_ok={m['m4']['ledger_matches_decisions']}")
    print(f"  M6 wall={m['m6']['wall_s']}s rss={m['m6']['peak_rss_mib']}MiB combo={m['m6']['combo']}")
    print(f"  M7 review_mismatch={m['m7']['review_mismatch']} M8 history_stable={m['m8']['history_stable']}")
    print(f"[check] report -> {Path(out_dir) / 'acceptance.json'}")
    return 0 if report["passes"] else 2


def cmd_demo(a: argparse.Namespace) -> int:
    work = Path(a.work) if a.work else Path("artifacts/demo")
    in_dir = work / "input"
    out_dir = work / "run"
    entries = a.entries if a.entries is not None else preset_entries("small")
    generate_dataset(in_dir, entries=entries, seed=a.seed, preset="small")
    summary = run_pipeline(in_dir, out_dir, batch_id="demo-small", publish=True)
    report = run_acceptance(in_dir, out_dir)
    print(f"[demo] entries={summary['entries']} coverage={summary['alignment_coverage']:.4f} "
          f"queue_ratio={summary['revision_queue_ratio']:.3f} wall={summary['resource']['wall_s']}s")
    print("[demo] acceptance:", "PASS" if report["passes"] else "FAIL")
    if not report["passes"]:
        for k, v in report["checks"].items():
            if not v:
                print("  failed check:", k)
        return 2
    return 0


def cmd_review(a: argparse.Namespace) -> int:
    store = AuditStore(a.db)
    try:
        if a.batch:
            rev = store.entry_review(a.batch, a.entry)
            if rev is None:
                print(f"未找到批次 {a.batch} 中条目 {a.entry}", file=sys.stderr)
                return 1
            _print_json(rev)
            return 0
        ids = [r["batch_id"] for r in store.conn.execute(
            "SELECT DISTINCT batch_id FROM entry_results WHERE entry_id=?", (a.entry,))]
        if not ids:
            print(f"数据库中无条目 {a.entry}", file=sys.stderr)
            return 1
        rev = store.entry_review(ids[-1], a.entry)
        _print_json(rev)
        return 0
    finally:
        store.close()


def cmd_history(a: argparse.Namespace) -> int:
    store = AuditStore(a.db)
    try:
        rows = store.history(a.entry)
        if not rows:
            print(f"数据库中无条目 {a.entry} 的历史裁定", file=sys.stderr)
            return 1
        if a.format == "json":
            _print_json(rows)
        else:
            for r in rows:
                print(f"{r['created_at']}  batch={r['batch_id']}  conclusion={r['conclusion']}  "
                      f"recommend={r['recommendation']}  categories={','.join(r['basis_categories'])}  "
                      f"mismatch={r['mismatch_count']} undecidable={r['undecidable_count']}")
        return 0
    finally:
        store.close()


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="main.py",
                                description="诗词吟诵词条读音裁定与合成朗读字位核验内核（离线）")
    sub = p.add_subparsers(dest="cmd", required=True)

    g = sub.add_parser("generate", help="生成可复现的题库输入（词条/规则/标准/PCM）")
    g.add_argument("--out", required=True)
    g.add_argument("--preset", choices=["small", "medium", "full"], default="small")
    g.add_argument("--entries", type=int, default=None)
    g.add_argument("--seed", type=int, default=20261212)
    g.set_defaults(func=cmd_generate)

    r = sub.add_parser("run", help="运行核算流水线")
    r.add_argument("--input", default=None)
    r.add_argument("--out", default=None)
    r.add_argument("--batch-id", default=None)
    r.add_argument("--db", default=None)
    r.add_argument("--publish", action="store_true", help="把本批结论写为跨批次当前口径")
    r.set_defaults(func=cmd_run)

    c = sub.add_parser("check", help="按独立标准复算全部验收指标")
    c.add_argument("--input", default=None)
    c.add_argument("--out", default=None)
    c.add_argument("--db", default=None)
    c.set_defaults(func=cmd_check)

    d = sub.add_parser("demo", help="一键小样本 生成+核算+验收")
    d.add_argument("--work", default=None)
    d.add_argument("--entries", type=int, default=None)
    d.add_argument("--seed", type=int, default=20261212)
    d.set_defaults(func=cmd_demo)

    rv = sub.add_parser("review", help="按条目回看逐字依据")
    rv.add_argument("--db", required=True)
    rv.add_argument("--entry", required=True)
    rv.add_argument("--batch", default=None)
    rv.set_defaults(func=cmd_review)

    h = sub.add_parser("history", help="按条目编号回查既往裁定（稳定）")
    h.add_argument("--db", required=True)
    h.add_argument("--entry", required=True)
    h.add_argument("--format", choices=["text", "json"], default="text")
    h.set_defaults(func=cmd_history)

    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
