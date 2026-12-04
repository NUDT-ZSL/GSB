import argparse
import json
import sys
from pathlib import Path

from .benchmark import benchmark_samples
from .config import load_config
from .errors import GSBError
from .pipeline import PROJECT_ROOT, analyze_sample
from .samples import generate_samples
from .storage import inspect_run, list_runs, persist_result
from .template import load_template
from .utils import canonical_json, write_json


def _add_common(parser):
    parser.add_argument("--config", default=None, help="配置文件路径，默认 config/default.json")
    parser.add_argument("--template", default=None, help="标准工序模板 JSON 路径")


def _build_parser():
    parser = argparse.ArgumentParser(
        prog="run_analysis.py",
        description="固定工位操作录像离线分析内核：检测、分段、保序对齐、判定、复核与 SQLite 回看。",
    )
    subparsers = parser.add_subparsers(dest="command")

    generate = subparsers.add_parser("generate", aliases=["generate-samples"], help="生成固定种子基准片段")
    generate.add_argument("--samples", "--samples-dir", dest="samples", default="samples")
    generate.add_argument("--force", action="store_true", help="覆盖已存在的帧图像")
    _add_common(generate)

    analyze = subparsers.add_parser("analyze", aliases=["run"], help="分析单个样本目录")
    analyze.add_argument("input", nargs="?", default=None, help="样本目录")
    analyze.add_argument("--input", dest="input_option", default=None, help="样本目录")
    analyze.add_argument("--out", default=None, help="结果 JSON 输出路径")
    analyze.add_argument("--db", default="artifacts/analysis.sqlite", help="SQLite 数据库路径")
    analyze.add_argument("--no-persist", action="store_true", help="不写入 SQLite")
    _add_common(analyze)

    benchmark = subparsers.add_parser("benchmark", aliases=["stats"], help="在基准片段上计算统计指标")
    benchmark.add_argument("samples", nargs="?", default="samples", help="样本根目录")
    benchmark.add_argument("--samples", "--samples-dir", dest="samples_option", default=None)
    benchmark.add_argument("--out", default="artifacts/benchmark_report.json")
    benchmark.add_argument("--report", dest="out", help=argparse.SUPPRESS)
    benchmark.add_argument("--db", default="artifacts/analysis.sqlite")
    benchmark.add_argument("--no-persist", action="store_true")
    benchmark.add_argument("--tolerance-frames", type=int, default=None)
    _add_common(benchmark)

    inspect = subparsers.add_parser("inspect", help="按步骤编号、时刻或运行标识回看证据")
    inspect.add_argument("--db", default="artifacts/analysis.sqlite")
    inspect.add_argument("--step", type=int, default=None)
    inspect.add_argument("--time", type=float, default=None)
    inspect.add_argument("--at", dest="time", type=float, default=None, help=argparse.SUPPRESS)
    inspect.add_argument("--case", default=None)
    inspect.add_argument("--run-id", default=None)
    inspect.add_argument("--out", default=None)
    inspect.add_argument("--list-runs", action="store_true")

    validate = subparsers.add_parser("validate-template", aliases=["validate"], help="校验标准工序模板")
    validate.add_argument("--template", default=None)
    validate.add_argument("template_positional", nargs="?", default=None)

    demo = subparsers.add_parser("demo", aliases=["all", "accept", "verify"], help="生成样本、跑基准、持久化并做回看验收")
    demo.add_argument("--samples", "--samples-dir", dest="samples", default="samples")
    demo.add_argument("--out", "--output-dir", dest="out", default="artifacts")
    demo.add_argument("--db", default=None)
    demo.add_argument("--regenerate", action="store_true")
    _add_common(demo)
    return parser


def _config(args):
    return load_config(args.config) if getattr(args, "config", None) else load_config()


def _template_path(args, config):
    if getattr(args, "template", None):
        return Path(args.template)
    configured = config.get("template_path")
    if configured:
        path = Path(configured)
        if not path.is_absolute():
            path = PROJECT_ROOT / path
        return path
    return None


def _print_or_write(payload, output_path=None, quiet=False):
    if output_path:
        write_json(output_path, payload)
    if not quiet:
        print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))


def command_generate(args):
    config = _config(args)
    template_path = _template_path(args, config)
    template = load_template(template_path) if template_path else None
    result = generate_samples(
        args.samples,
        force=args.force,
        template_steps=template["step_numbers"] if template else None,
    )
    print(
        f"已生成 {len(result['cases'])} 个基准片段到 {Path(args.samples).resolve()}；"
        f"总帧数 {sum(item['frame_count'] for item in result['cases'])}"
    )
    return 0


def command_analyze(args):
    config = _config(args)
    input_dir = args.input_option or args.input
    if not input_dir:
        raise GSBError(
            "analyze 需要样本目录，例如 python run_analysis.py analyze samples/mixed",
            code="E_CLI_INPUT",
        )
    template_path = _template_path(args, config)
    result = analyze_sample(input_dir, config=config, template_path=template_path)
    if not args.no_persist:
        persist_result(result, args.db)
    out_path = args.out
    if out_path is None:
        out_path = f"artifacts/{result['case_id']}_result.json"
    write_json(out_path, result)
    summary = {
        "case_id": result["case_id"],
        "run_id": result["run_id"],
        "out": str(Path(out_path).resolve()),
        "db": None if args.no_persist else str(Path(args.db).resolve()),
        "statistics": result["statistics"],
        "path": result["alignment"]["path_string"],
        "missing_steps": result["alignment"]["missing_steps"],
        "review_clips": [
            {
                "clip_id": clip["clip_id"],
                "start_time_sec": clip["start_time_sec"],
                "end_time_sec": clip["end_time_sec"],
                "reason": clip["reason"],
                "involved_steps": clip["involved_steps"],
            }
            for clip in result["review_clips"]
        ],
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


def command_benchmark(args):
    config = _config(args)
    template_path = _template_path(args, config)
    samples = args.samples_option or args.samples
    database_path = None if args.no_persist else args.db
    report = benchmark_samples(
        samples,
        config=config,
        template_path=template_path,
        database_path=database_path,
        tolerance=args.tolerance_frames,
    )
    write_json(args.out, report)
    print(
        f"基准用例 {report['summary']['case_count']} 个；全部通过={report['summary']['all_passed']}；"
        f"边界平均偏差 {report['summary']['mean_boundary_abs_deviation_frames']} 帧；"
        f"阶段对齐准确率 {report['summary']['mean_stage_alignment_accuracy']:.3f}；"
        f"遗漏 P/R={report['summary']['omission']['precision']:.3f}/{report['summary']['omission']['recall']:.3f}。"
    )
    print(f"报告：{Path(args.out).resolve()}")
    return 0


def command_inspect(args):
    if args.list_runs:
        runs = list_runs(args.db)
        _print_or_write({"runs": runs}, args.out)
        return 0
    if args.step is None and args.time is None:
        runs = list_runs(args.db)
        _print_or_write(
            {
                "message": "未指定 --step 或 --time；以下为可回看的运行记录",
                "runs": runs,
            },
            args.out,
        )
        return 0
    payload = inspect_run(
        args.db,
        step_no=args.step,
        time_sec=args.time,
        run_id=args.run_id,
        case_id=args.case,
    )
    if payload is None:
        raise GSBError(
            f"数据库中未找到匹配运行：db={args.db}, case={args.case}, run_id={args.run_id}",
            code="E_DB_RUN_NOT_FOUND",
        )
    _print_or_write(payload, args.out)
    return 0


def command_validate_template(args):
    config = _config(args)
    template_path = Path(args.template) if args.template else None
    if template_path is None and args.template_positional:
        template_path = Path(args.template_positional)
    if template_path is None:
        template_path = _template_path(args, config)
    template = load_template(template_path)
    payload = {
        "valid": True,
        "template_id": template["template_id"],
        "title": template["title"],
        "step_count": len(template["steps"]),
        "steps": template["steps"],
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


def _sample_ready(samples_dir):
    index_path = Path(samples_dir) / "index.json"
    if not index_path.exists():
        return False
    try:
        index = json.loads(index_path.read_text(encoding="utf-8"))
    except Exception:
        return False
    for item in index.get("cases", []):
        case_dir = Path(samples_dir) / item["directory"]
        if not (case_dir / "manifest.json").exists() or not (case_dir / "truth.json").exists():
            return False
        manifest = json.loads((case_dir / "manifest.json").read_text(encoding="utf-8"))
        frames = manifest.get("frames") or []
        if not frames or not all((case_dir / frame).exists() for frame in frames):
            return False
    return True


def command_demo(args):
    config = _config(args)
    template_path = _template_path(args, config)
    template = load_template(template_path)
    samples_dir = Path(args.samples)
    if args.regenerate or not _sample_ready(samples_dir):
        generate_samples(samples_dir, force=args.regenerate, template_steps=template["step_numbers"])
    output_dir = Path(args.out)
    output_dir.mkdir(parents=True, exist_ok=True)
    database_path = Path(args.db) if args.db else output_dir / "analysis.sqlite"
    if database_path.exists():
        database_path.unlink()

    benchmark_report = benchmark_samples(
        samples_dir,
        config=config,
        template_path=template_path,
        database_path=database_path,
    )
    benchmark_path = output_dir / "benchmark_report.json"
    write_json(benchmark_path, benchmark_report)

    mixed = analyze_sample(samples_dir / "mixed", config=config, template_path=template_path)
    persist_result(mixed, database_path)
    mixed_path = output_dir / "mixed_result.json"
    write_json(mixed_path, mixed)
    inspect_step7 = inspect_run(database_path, step_no=7, case_id="mixed")
    inspect_time2 = inspect_run(database_path, time_sec=2.0, case_id="mixed")
    inspect_inversion = inspect_run(database_path, step_no=3, case_id="inversion")
    if inspect_step7 is None or inspect_time2 is None or inspect_inversion is None:
        raise GSBError("SQLite 回看验收失败：未找到 mixed 运行记录", code="E_DB_LOOKUP")
    write_json(output_dir / "inspect_step7.json", inspect_step7)
    write_json(output_dir / "inspect_time_2s.json", inspect_time2)
    write_json(output_dir / "inspect_inversion_step3.json", inspect_inversion)

    # Determinism: analysis payload and database query payload must be identical
    # after a second run of the same inputs.
    mixed_again = analyze_sample(samples_dir / "mixed", config=config, template_path=template_path)
    persist_result(mixed_again, database_path)
    inspect_step7_again = inspect_run(database_path, step_no=7, case_id="mixed")
    inspect_time2_again = inspect_run(database_path, time_sec=2.0, case_id="mixed")
    inspect_inversion_again = inspect_run(database_path, step_no=3, case_id="inversion")
    deterministic = (
        canonical_json(mixed) == canonical_json(mixed_again)
        and canonical_json(inspect_step7) == canonical_json(inspect_step7_again)
        and canonical_json(inspect_time2) == canonical_json(inspect_time2_again)
        and canonical_json(inspect_inversion)
        == canonical_json(inspect_inversion_again)
    )

    omission_7 = [
        item
        for item in mixed["findings"]["omissions"]
        if item.get("step_no") == 7
    ]
    checks = [
        {
            "name": "benchmark_all_passed",
            "passed": benchmark_report["summary"]["all_passed"],
            "detail": benchmark_report["summary"],
        },
        {
            "name": "occlusion_review_present",
            "passed": len(mixed["review_clips"]) >= 1
            and all(clip["manual_review_required"] for clip in mixed["review_clips"]),
            "detail": [clip["clip_id"] for clip in mixed["review_clips"]],
        },
        {
            "name": "mixed_omission_and_rollback_found",
            "passed": bool(omission_7)
            and any(
                item["status"] == "omitted" and not item["in_review"]
                for item in omission_7
            )
            and bool(mixed["findings"]["rollbacks"]),
            "detail": {
                "omission": omission_7,
                "rollbacks": mixed["findings"]["rollbacks"],
            },
        },
        {
            "name": "step_lookup_has_alignment_evidence",
            "passed": bool(inspect_step7["findings"])
            and bool(inspect_step7["alignment_path"])
            and len(inspect_step7["frame_evidence"]) > 0,
            "detail": {
                "finding_count": len(inspect_step7["findings"]),
                "path_count": len(inspect_step7["alignment_path"]),
                "frame_count": len(inspect_step7["frame_evidence"]),
            },
        },
        {
            "name": "time_lookup_has_review_and_rollback",
            "passed": bool(inspect_time2["review_clips"])
            and any(item["_storage"]["kind"] == "rollback" for item in inspect_time2["findings"]),
            "detail": {
                "review_clips": [clip["clip_id"] for clip in inspect_time2["review_clips"]],
                "findings": [item["finding_id"] for item in inspect_time2["findings"]],
            },
        },
        {
            "name": "inversion_lookup_has_position_pair",
            "passed": any(
                item["_storage"]["kind"] == "inversion"
                for item in inspect_inversion["findings"]
            )
            and bool(inspect_inversion["alignment_path"]),
            "detail": {
                "findings": [
                    {
                        "finding_id": item["finding_id"],
                        "position_pair": item.get("position_pair"),
                    }
                    for item in inspect_inversion["findings"]
                    if item["_storage"]["kind"] == "inversion"
                ]
            },
        },
        {
            "name": "repeat_run_records_identical",
            "passed": deterministic,
            "detail": {"run_id": mixed["run_id"]},
        },
        {
            "name": "sqlite_run_count",
            "passed": len(list_runs(database_path)) == 6,
            "detail": {"run_count": len(list_runs(database_path))},
        },
    ]
    acceptance = {
        "ok": all(check["passed"] for check in checks),
        "algorithm_version": config.get("algorithm_version", "gsb-1.0.0"),
        "benchmark_summary": benchmark_report["summary"],
        "checks": checks,
        "artifacts": {
            "benchmark_report": str(benchmark_path.resolve()),
            "mixed_result": str(mixed_path.resolve()),
            "database": str(database_path.resolve()),
            "inspect_step7": str((output_dir / "inspect_step7.json").resolve()),
            "inspect_time_2s": str((output_dir / "inspect_time_2s.json").resolve()),
            "inspect_inversion_step3": str(
                (output_dir / "inspect_inversion_step3.json").resolve()
            ),
        },
    }
    write_json(output_dir / "acceptance_report.json", acceptance)
    print(
        f"验收{'通过' if acceptance['ok'] else '未通过'}：{len(checks)} 项检查；"
        f"基准 {benchmark_report['summary']['case_count']} 个用例全部通过="
        f"{benchmark_report['summary']['all_passed']}；"
        f"SQLite 运行记录 {len(list_runs(database_path))} 条。"
    )
    for check in checks:
        print(f"  [{'PASS' if check['passed'] else 'FAIL'}] {check['name']}")
    print(f"验收报告：{(output_dir / 'acceptance_report.json').resolve()}")
    return 0 if acceptance["ok"] else 2


def main(argv=None):
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return 0
    handlers = {
        "generate": command_generate,
        "generate-samples": command_generate,
        "analyze": command_analyze,
        "run": command_analyze,
        "benchmark": command_benchmark,
        "stats": command_benchmark,
        "inspect": command_inspect,
        "validate-template": command_validate_template,
        "validate": command_validate_template,
        "demo": command_demo,
        "all": command_demo,
        "accept": command_demo,
        "verify": command_demo,
    }
    handler = handlers.get(args.command)
    if handler is None:
        parser.error(f"未知命令：{args.command}")
    try:
        return handler(args)
    except GSBError as exc:
        print(json.dumps(exc.as_dict(), ensure_ascii=False, indent=2), file=sys.stderr)
        return 2
    except Exception as exc:
        print(
            json.dumps(
                {
                    "ok": False,
                    "error": {"code": "E_INTERNAL", "message": str(exc)},
                },
                ensure_ascii=False,
                indent=2,
            ),
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
