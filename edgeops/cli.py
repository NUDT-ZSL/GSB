"""edgeops 命令行入口：gen / catalog / run / verify / diagnose / boundary / demo。"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from . import __version__
from .catalog import build_catalog
from .engine import run_pipeline
from .generate import generate_dataset
from .ledger import query_diagnosis, render_diagnosis_text, write_ledger
from .store import load_dataset, read_json, write_json
from .verify import (
    reproducibility_check,
    run_boundary_suite,
    verify_database,
    verify_plan,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_INPUT = "input/rainy_season"
DEFAULT_OUTPUT = "output/rainy_season"
DEFAULT_SAMPLES = str(REPO_ROOT / "samples" / "boundary")


def _dump(obj: Any) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True))


def _cmd_gen(args: argparse.Namespace) -> int:
    manifest = generate_dataset(
        args.out, seed=args.seed, n_terminals=args.terminals, n_stations=args.stations,
        n_packages=args.packages, events_per_terminal=args.events_per_terminal,
    )
    print(f"[gen] 种子 {args.seed} 已生成确定性输入到 {Path(args.out).resolve()}")
    print(f"[gen] 计数：{json.dumps(manifest['counts'], ensure_ascii=False)}")
    for name, digest in manifest["file_sha256"].items():
        print(f"[gen]   {name} sha256={digest[:16]}…")
    print("[gen] 重复运行（含不同工作目录）将产出逐字节一致的文件。")
    return 0


def _load_catalog(args: argparse.Namespace):
    dataset = load_dataset(
        args.input,
        packages_path=getattr(args, "packages_path", None),
        terminals_path=getattr(args, "terminals_path", None),
        stations_path=getattr(args, "stations_path", None),
        events_path=getattr(args, "events_path", None),
    )
    return build_catalog(dataset)


def _cmd_catalog(args: argparse.Namespace) -> int:
    catalog = _load_catalog(args)
    write_json(args.output, catalog)
    print(f"[catalog] 统一目录已写出：{Path(args.output).resolve()}")
    print(f"[catalog] 条目计数：{json.dumps(catalog['counts'], ensure_ascii=False)}")
    if catalog["warnings"]:
        print(f"[catalog] 告警 {len(catalog['warnings'])} 条：")
        for warning in catalog["warnings"][:20]:
            print(f"  - [{warning['code']}] {warning['ref']}: {warning['message']}")
    return 0


def _run_pipeline_to_files(input_dir: str, out_dir: str,
                           paths: dict[str, str] | None = None) -> tuple[dict[str, Any], dict[str, Any], Path, dict[str, Any]]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    dataset = load_dataset(input_dir, **(paths or {}))
    catalog = build_catalog(dataset)
    write_json(out / "catalog.json", catalog)
    plan = run_pipeline(catalog)
    write_json(out / "plan.json", plan)
    db_path = write_ledger(out / "ledger.sqlite3", catalog, plan)
    report = verify_plan(catalog, plan)
    write_json(out / "verify_report.json", report)
    db_check = verify_database(db_path, plan)
    if not db_check["passed"]:
        report["db_crosscheck"] = {"passed": False, "issues": db_check["issues"]}
        write_json(out / "verify_report.json", report)
    return catalog, plan, db_path, report


def _cmd_run(args: argparse.Namespace) -> int:
    paths = {k: v for k, v in {
        "packages_path": args.packages_path, "terminals_path": args.terminals_path,
        "stations_path": args.stations_path, "events_path": args.events_path,
    }.items() if v}
    catalog, plan, db_path, report = _run_pipeline_to_files(args.input, args.out, paths)
    summary = plan["summary"]
    print("[run] 目录条目：" + json.dumps(catalog["counts"], ensure_ascii=False))
    print("[run] 排程汇总：" + json.dumps(summary, ensure_ascii=False))
    print(f"[run] 输出目录：{Path(args.out).resolve()}")
    print(f"[run]   catalog.json / plan.json / verify_report.json / {db_path.name}")
    if report["passed"]:
        print(f"[run] 回放验证全部通过（{len(report['checks'])} 项检查）。")
    else:
        print("[run] 回放验证发现失败项：")
        for failed in report["failed"]:
            print(f"  ✗ {failed['id']}: {failed['name']} -> {failed['detail']}")
    db_issues = report.get("db_crosscheck", {}).get("issues")
    if db_issues:
        print("[run] SQLite 台账交叉核对问题：")
        for issue in db_issues:
            print(f"  ✗ {issue}")
    return 0 if report["passed"] and not db_issues else 1


def _cmd_verify(args: argparse.Namespace) -> int:
    catalog = _load_catalog(args)
    plan = read_json(args.plan)
    report = verify_plan(catalog, plan)
    for check in report["checks"]:
        mark = "PASS" if check["passed"] else "FAIL"
        print(f"[{mark}] {check['id']}: {check['name']}")
        if not check["passed"]:
            print(f"       详情：{json.dumps(check['detail'], ensure_ascii=False)[:2000]}")
    db_path = Path(args.db) if args.db else Path(args.plan).parent / "ledger.sqlite3"
    if db_path.is_file():
        db_check = verify_database(db_path, plan)
        print(f"[{'PASS' if db_check['passed'] else 'FAIL'}] sqlite_crosscheck: SQLite 台账与 JSON 账目核对")
        if not db_check["passed"]:
            for issue in db_check["issues"]:
                print(f"       {issue}")
            report["db_crosscheck"] = db_check
    if args.report:
        write_json(args.report, report)
        print(f"[verify] 报告已写出：{Path(args.report).resolve()}")
    print(f"[verify] 结论：{'全部通过' if report['passed'] else '存在失败'}")
    return 0 if report["passed"] else 1


def _cmd_diagnose(args: argparse.Namespace) -> int:
    view = query_diagnosis(args.db, station=args.station, window=args.window, package=args.package)
    if args.format == "json":
        _dump(view)
    else:
        print(render_diagnosis_text(view))
    return 0


def _cmd_boundary(args: argparse.Namespace) -> int:
    suite = run_boundary_suite(args.samples)
    print("=== 人工构造边界样本核对 ===")
    for case in suite["cases"]:
        mark = "PASS" if case["passed"] else "FAIL"
        print(f"[{mark}] {case['case_id']}：{case['description']}")
        print(f"       排程 {case['summary']['packages_scheduled']} 包 / 未匹配 {case['summary']['packages_unmatched']} "
              f"/ 回退 {case['summary']['fallback_count']}；回放验证 {'通过' if case['verify_passed'] else '失败'}")
        for diff in case["diffs"]:
            print(f"       ✗ {diff}")
    repro = reproducibility_check(seed=args.repro_seed) if not args.skip_repro else {"passed": True, "issues": []}
    print("=== 确定性生成逐字节复现 ===")
    print(f"[{'PASS' if repro['passed'] else 'FAIL'}] 同种子跨目录重复生成比对（种子 {args.repro_seed}）")
    for issue in repro.get("issues", []):
        print(f"       ✗ {issue}")
    report = {"boundary_suite": suite, "reproducibility": repro}
    write_json(args.report, report)
    print(f"[boundary] 报告已写出：{Path(args.report).resolve()}")
    ok = suite["all_passed"] and repro["passed"]
    print(f"[boundary] 总体结论：{'全部一致' if ok else '存在不一致'}")
    return 0 if ok else 1


def _cmd_demo(args: argparse.Namespace) -> int:
    print("########## 1/4 确定性生成雨季巡检输入 ##########")
    manifest = generate_dataset(args.input_dir, seed=args.seed)
    print(f"种子 {args.seed} -> {Path(args.input_dir).resolve()}")
    print(json.dumps(manifest["counts"], ensure_ascii=False))

    print("\n########## 2/4 建立目录 + 匹配排程 + SQLite 台账 ##########")
    catalog, plan, db_path, report = _run_pipeline_to_files(args.input_dir, args.output_dir)
    print("目录计数：" + json.dumps(catalog["counts"], ensure_ascii=False))
    print("排程汇总：" + json.dumps(plan["summary"], ensure_ascii=False))
    if not report["passed"]:
        print("回放验证失败：")
        for failed in report["failed"]:
            print(f"  ✗ {failed['id']}: {failed['detail']}")

    print("\n########## 3/4 逐站诊断视图（EDGE-06 / 西沟回退场景） ##########")
    view = query_diagnosis(db_path, station="EDGE-06")
    print(render_diagnosis_text(view))

    print("\n########## 4/4 人工边界样本 + 复现性核对 ##########")
    suite = run_boundary_suite(DEFAULT_SAMPLES)
    for case in suite["cases"]:
        print(f"[{'PASS' if case['passed'] else 'FAIL'}] {case['case_id']}")
        for diff in case["diffs"]:
            print(f"    ✗ {diff}")
    repro = reproducibility_check(seed=args.seed)
    print(f"[{'PASS' if repro['passed'] else 'FAIL'}] 跨目录逐字节复现")
    for issue in repro.get("issues", []):
        print(f"    ✗ {issue}")
    ok = report["passed"] and suite["all_passed"] and repro["passed"]
    print("\n=== DEMO 结论：" + ("全部验收项通过 ===" if ok else "存在失败项，见上方日志 ==="))
    return 0 if ok else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="edgeops",
        description="山区步道巡检终端-边缘站匹配、就地转码排程与诊断工具（纯标准库）",
    )
    parser.add_argument("--version", action="version", version=f"edgeops {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_gen = sub.add_parser("gen", help="按固定种子生成确定性测试输入")
    p_gen.add_argument("--out", default="input/rainy_season", help="输出目录（默认 input/rainy_season）")
    p_gen.add_argument("--seed", type=int, default=20261202)
    p_gen.add_argument("--terminals", type=int, default=7)
    p_gen.add_argument("--stations", type=int, default=7)
    p_gen.add_argument("--packages", type=int, default=26)
    p_gen.add_argument("--events-per-terminal", type=int, default=2)
    p_gen.set_defaults(func=_cmd_gen)

    p_cat = sub.add_parser("catalog", help="解析输入并输出归一化统一目录 JSON")
    p_cat.add_argument("--input", default=DEFAULT_INPUT)
    p_cat.add_argument("--output", default="output/catalog.json")
    p_cat.add_argument("--packages-path", default=None)
    p_cat.add_argument("--terminals-path", default=None)
    p_cat.add_argument("--stations-path", default=None)
    p_cat.add_argument("--events-path", default=None)
    p_cat.set_defaults(func=_cmd_catalog)

    p_run = sub.add_parser("run", help="构建目录、匹配、排程、回退、写 JSON+SQLite 并回放验证")
    p_run.add_argument("--input", default=DEFAULT_INPUT)
    p_run.add_argument("--out", default=DEFAULT_OUTPUT)
    p_run.add_argument("--packages-path", default=None)
    p_run.add_argument("--terminals-path", default=None)
    p_run.add_argument("--stations-path", default=None)
    p_run.add_argument("--events-path", default=None)
    p_run.set_defaults(func=_cmd_run)

    p_ver = sub.add_parser("verify", help="逐窗口回放验证 plan 合法性与账目一致性")
    p_ver.add_argument("--input", default=DEFAULT_INPUT)
    p_ver.add_argument("--plan", default=f"{DEFAULT_OUTPUT}/plan.json")
    p_ver.add_argument("--db", default=f"{DEFAULT_OUTPUT}/ledger.sqlite3")
    p_ver.add_argument("--report", default=None)
    p_ver.add_argument("--packages-path", default=None)
    p_ver.add_argument("--terminals-path", default=None)
    p_ver.add_argument("--stations-path", default=None)
    p_ver.add_argument("--events-path", default=None)
    p_ver.set_defaults(func=_cmd_verify)

    p_diag = sub.add_parser("diagnose", help="逐站占用诊断视图（可按站点/窗口/包筛选）")
    p_diag.add_argument("--db", default=f"{DEFAULT_OUTPUT}/ledger.sqlite3")
    p_diag.add_argument("--station", default=None)
    p_diag.add_argument("--window", default=None)
    p_diag.add_argument("--package", default=None)
    p_diag.add_argument("--format", choices=["text", "json"], default="text")
    p_diag.set_defaults(func=_cmd_diagnose)

    p_b = sub.add_parser("boundary", help="运行人工边界样本核对与确定性复现检查")
    p_b.add_argument("--samples", default=DEFAULT_SAMPLES)
    p_b.add_argument("--report", default="output/boundary_report.json")
    p_b.add_argument("--repro-seed", type=int, default=20261202)
    p_b.add_argument("--skip-repro", action="store_true")
    p_b.set_defaults(func=_cmd_boundary)

    p_demo = sub.add_parser("demo", help="一键跑通生成→排程→诊断→边界核对全流程")
    p_demo.add_argument("--input-dir", default=DEFAULT_INPUT)
    p_demo.add_argument("--output-dir", default=DEFAULT_OUTPUT)
    p_demo.add_argument("--seed", type=int, default=20261202)
    p_demo.set_defaults(func=_cmd_demo)
    return parser


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8")
            except (ValueError, OSError):
                pass
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except (FileNotFoundError, ValueError, json.JSONDecodeError) as exc:
        print(f"[error] {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
