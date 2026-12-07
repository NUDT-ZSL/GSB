#!/usr/bin/env python3
"""luthier_geom 本地入口：样本生成 / 文本解析 / 方案生成 / 局部修改 / 续算 / 比选 / 验收。

示例：
  python3 run.py fixtures --data-dir data --seed 20261208
  python3 run.py parse --input data/descriptions.json --sample SMP-DEG-BROKEN --output out/parse
  python3 run.py generate --sample SMP-000-PROMPT --policy safe --root plans
  python3 run.py modify --scheme plans/SMP-000-PROMPT__safe__s20261208__xxxxxxxx \
      --part back --region lower_bout --delta-mm 0.6 --root plans
  python3 run.py compare --root plans
  python3 run.py verify --report artifacts/acceptance/acceptance_report.json
  python3 run.py all --root plans
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from luthier_geom import DEFAULT_SEED
from luthier_geom.constraints import analyze_text, load_params
from luthier_geom.fixtures import (
    DATA_DIR, get_sample, load_descriptions, write_fixtures,
)
from luthier_geom.pipeline import (
    compare_schemes, generate_scheme, modify_scheme, resume_scheme, run_batch_scan,
)


def _cmd_fixtures(args: argparse.Namespace) -> int:
    paths = write_fixtures(args.data_dir, args.seed)
    print(json.dumps({k: str(v) for k, v in paths.items()}, ensure_ascii=False, indent=2))
    return 0


def _cmd_parse(args: argparse.Namespace) -> int:
    params = load_params(args.params) if args.params else load_params()
    text = args.text
    sample_id = args.sample
    if text is None:
        input_path = Path(args.input) if args.input else (DATA_DIR / "descriptions.json")
        if input_path.suffix == ".json" and sample_id:
            payload = json.loads(input_path.read_text(encoding="utf-8"))
            sample = get_sample(payload, sample_id)
            text = sample["text"]
        elif input_path.suffix in (".txt", ".md"):
            text = input_path.read_text(encoding="utf-8")
        else:
            payload = json.loads(input_path.read_text(encoding="utf-8"))
            sample = get_sample(payload, sample_id or "SMP-000-PROMPT")
            text = sample["text"]
    result = analyze_text(text, params)
    out = Path(args.output) if args.output else Path("parse_out")
    if out.suffix == ".json":
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[parse] wrote {out}")
    else:
        out.mkdir(parents=True, exist_ok=True)
        (out / "constraints.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        summary = {
            "sample": sample_id or "raw-text",
            "constraint_count": len(result["constraints"]),
            "unknowns": result["unknown_terms"],
            "conflict_count": len(result["conflicts"]),
        }
        (out / "parse_summary.json").write_text(
            json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[parse] {json.dumps(summary, ensure_ascii=False)}")
    return 0


def _cmd_generate(args: argparse.Namespace) -> int:
    payload = load_descriptions(args.input) if args.input else load_descriptions()
    params = load_params(args.params) if args.params else load_params()
    result = generate_scheme(
        sample_id=args.sample, payload=payload, params=params, seed=args.seed,
        policy=args.policy, root=args.root, grid_h=args.grid_h,
        with_mesh=not args.no_mesh)
    print(json.dumps(result["summary"], ensure_ascii=False, indent=2))
    return 0


def _cmd_batch(args: argparse.Namespace) -> int:
    payload = load_descriptions(args.input) if args.input else load_descriptions()
    params = load_params(args.params) if args.params else load_params()
    report = run_batch_scan(payload, params, args.seed, grid_h=args.grid_h)
    out = Path(args.output) if args.output else Path(args.root) / "batch_scan.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[batch] total={report['total']} bad={report['bad']} elapsed={report['elapsed_s']}s")
    return 0 if not report["bad"] else 1


def _cmd_modify(args: argparse.Namespace) -> int:
    modification = {"part": args.part, "region": args.region,
                    "delta_mm": args.delta_mm}
    if args.value_mm is not None:
        modification["value_mm"] = args.value_mm
    diff = modify_scheme(args.root, args.scheme, modification,
                         out_root=args.out_root or args.root)
    print(json.dumps({k: diff[k] for k in ("new_scheme", "affected_blocks",
                                           "changed_voxels_total", "full_regen_compare")},
                     ensure_ascii=False, indent=2))
    return 0 if diff["full_regen_compare"]["equal"] else 2


def _cmd_resume(args: argparse.Namespace) -> int:
    result = resume_scheme(args.scheme, args.root, args.from_round)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["match"] else 2


def _cmd_compare(args: argparse.Namespace) -> int:
    report = compare_schemes(args.root)
    print(f"[compare] count={report['count']} top={report['top']}")
    for row in report["ranking"][:10]:
        print(f"  #{row['rank']} {row['scheme_id']} viol={row['violations']} "
              f"conflicts={row['conflicts']} thick={row['thickness_compliance']}")
    return 0


def _cmd_verify(args: argparse.Namespace) -> int:
    from luthier_geom.acceptance import run_acceptance
    report = run_acceptance(root=args.root, report_path=args.report, seed=args.seed,
                            skip_batch=args.skip_batch)
    print(f"[verify] 验收 {report['passed']}/{report['total']} 通过; 报告: {args.report}")
    return 0 if report["all_passed"] else 1


def _cmd_all(args: argparse.Namespace) -> int:
    from luthier_geom.acceptance import build_demo_set
    write_fixtures(args.data_dir, args.seed)
    build_demo_set(args.root, args.seed)
    compare_schemes(args.root)
    from luthier_geom.acceptance import run_acceptance
    report = run_acceptance(root=args.root, report_path=args.report, seed=args.seed,
                            skip_batch=args.skip_batch, reuse_demo=True)
    return 0 if report["all_passed"] else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="run.py",
        description="乐器描述文本 -> 可比琴体几何方案：解析/生成/增量修改/比选/核验")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED, help="固定随机种子")
    sub = parser.add_subparsers(dest="command", required=True)

    p_fix = sub.add_parser("fixtures", help="按固定种子生成样本与形态标注")
    p_fix.add_argument("--data-dir", default=str(DATA_DIR))
    p_fix.set_defaults(func=_cmd_fixtures)

    p_parse = sub.add_parser("parse", help="解析文本/样本为结构化约束清单")
    p_parse.add_argument("--input", "-i", default=None, help="descriptions.json 或文本文件")
    p_parse.add_argument("--sample", "-s", default=None, help="样本 ID")
    p_parse.add_argument("--text", default=None, help="直接传入文本")
    p_parse.add_argument("--params", default=None)
    p_parse.add_argument("--output", "-o", default=None, help="输出 JSON 文件或目录")
    p_parse.set_defaults(func=_cmd_parse)

    p_gen = sub.add_parser("generate", help="生成单个方案")
    p_gen.add_argument("--input", "-i", default=None)
    p_gen.add_argument("--sample", "-s", default="SMP-000-PROMPT")
    p_gen.add_argument("--params", default=None)
    p_gen.add_argument("--policy", choices=["safe", "faithful"], default="safe")
    p_gen.add_argument("--root", default="plans")
    p_gen.add_argument("--grid-h", type=float, default=None)
    p_gen.add_argument("--no-mesh", action="store_true")
    p_gen.add_argument("--seed", type=int, default=DEFAULT_SEED)
    p_gen.set_defaults(func=_cmd_generate)

    p_batch = sub.add_parser("batch", help="24 份种子批量样本合法性扫描")
    p_batch.add_argument("--input", "-i", default=None)
    p_batch.add_argument("--params", default=None)
    p_batch.add_argument("--root", default="plans")
    p_batch.add_argument("--grid-h", type=float, default=2.0)
    p_batch.add_argument("--output", "-o", default=None)
    p_batch.add_argument("--seed", type=int, default=DEFAULT_SEED)
    p_batch.set_defaults(func=_cmd_batch)

    p_mod = sub.add_parser("modify", help="局部结构约束修改与增量重算")
    p_mod.add_argument("--scheme", required=True, help="方案目录名或路径")
    p_mod.add_argument("--root", default="plans")
    p_mod.add_argument("--out-root", default=None)
    p_mod.add_argument("--part", choices=["top", "back"], default="back")
    p_mod.add_argument("--region", default="lower_bout",
                       help="lower_bout/lower_waist/waist/upper_waist/upper_bout/ALL")
    p_mod.add_argument("--delta-mm", type=float, default=0.6)
    p_mod.add_argument("--value-mm", type=float, default=None)
    p_mod.set_defaults(func=_cmd_modify)

    p_res = sub.add_parser("resume", help="从第 N 轮快照继续生成")
    p_res.add_argument("--scheme", required=True)
    p_res.add_argument("--root", default="plans")
    p_res.add_argument("--from-round", type=int, default=2)
    p_res.set_defaults(func=_cmd_resume)

    p_cmp = sub.add_parser("compare", help="多方案按合规性/冲突数比选")
    p_cmp.add_argument("--root", default="plans")
    p_cmp.set_defaults(func=_cmd_compare)

    p_ver = sub.add_parser("verify", help="运行 31 项已知答案验收套件")
    p_ver.add_argument("--root", default="plans")
    p_ver.add_argument("--report", default="artifacts/acceptance/acceptance_report.json")
    p_ver.add_argument("--skip-batch", action="store_true")
    p_ver.add_argument("--seed", type=int, default=DEFAULT_SEED)
    p_ver.set_defaults(func=_cmd_verify)

    p_all = sub.add_parser("all", help="一键：样本+演示方案集+修改+比选+验收")
    p_all.add_argument("--root", default="plans")
    p_all.add_argument("--data-dir", default=str(DATA_DIR))
    p_all.add_argument("--report", default="artifacts/acceptance/acceptance_report.json")
    p_all.add_argument("--skip-batch", action="store_true")
    p_all.add_argument("--seed", type=int, default=DEFAULT_SEED)
    p_all.set_defaults(func=_cmd_all)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args) or 0)


if __name__ == "__main__":
    raise SystemExit(main())
