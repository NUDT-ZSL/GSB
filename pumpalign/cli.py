"""命令行入口：generate / align / align-one / evaluate / all / remark。"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys

from . import paths


def _cmd_generate(args) -> dict:
    from . import fixture
    manifest = fixture.generate_dataset(scale=args.scale, force=args.force)
    print(f"[generate] scale={manifest['scale']} files={manifest['n_files']} "
          f"duration={manifest['total_duration_min']} min "
          f"tokens={manifest['total_tokens']} "
          f"fragments={manifest['n_annotation_fragments']} "
          f"labels={manifest['n_annotation_labels']} "
          f"kw_labels={manifest['n_annotation_keyword_labels']}")
    for f in manifest["files"]:
        print(f"  - {f['stem']}: {f['duration_s']}s, {f['n_tokens']} tokens")
    return manifest


def _cmd_align_one(args) -> None:
    from .aligner import align_file
    from .glossary import Glossary
    paths.ensure_dirs()
    glossary = Glossary.load(paths.GLOSSARY_PATH)
    audio_path = paths.AUDIO_DIR / f"{args.stem}.wav"
    transcript_path = paths.TRANSCRIPT_DIR / f"{args.stem}.txt"
    result = align_file(audio_path, transcript_path, glossary)
    result["stem"] = args.stem
    part_path = paths.PART_DIR / f"{args.stem}.json"
    part_path.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    perf_path = paths.PERF_DIR / f"{args.stem}.json"
    perf_path.write_text(json.dumps(result["perf"], ensure_ascii=False, indent=2),
                          encoding="utf-8")
    flagged = sum(1 for r in result["rows"] if r["low_conf"])
    print(f"[align-one] {args.stem}: tokens={len(result['rows'])} "
          f"low_conf={flagged} perf={result['perf']}")


def _cmd_align(args) -> dict:
    from . import pipeline
    manifest = pipeline.load_manifest()
    paths.ensure_dirs()
    env = os.environ.copy()
    env["PYTHONPATH"] = str(paths.WORKDIR) + os.pathsep + env.get("PYTHONPATH", "")
    for var in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS",
                "NUMEXPR_NUM_THREADS"):
        env.setdefault(var, "4")
    env.setdefault("MALLOC_ARENA_MAX", "2")
    for f in manifest["files"]:
        stem = f["stem"]
        if args.stem and stem != args.stem:
            continue
        proc = subprocess.run(
            [sys.executable, "-m", "pumpalign.cli", "align-one", "--stem", stem],
            cwd=str(paths.WORKDIR), env=env, capture_output=True, text=True)
        if proc.returncode != 0:
            sys.stdout.write(proc.stdout)
            sys.stderr.write(proc.stderr)
            raise SystemExit(f"align-one failed for {stem} (exit {proc.returncode})")
        if proc.stdout.strip():
            print(proc.stdout.strip())
    summary = pipeline.aggregate()
    print(f"[align] aggregated rows={summary['n_rows']} review={summary['n_review']} "
          f"anchors={summary['n_anchors']} roundtrip_ok={summary['roundtrip']['ok']} "
          f"tokenization_complete={summary['tokenization']['all_complete']}")
    if not summary["roundtrip"]["ok"]:
        print("[align] roundtrip errors:", summary["roundtrip"]["errors"])
    return summary


def _cmd_evaluate(args) -> dict:
    from . import evaluate
    report = evaluate.run_evaluation()
    evaluate.print_summary(report)
    if args.assert_pass and not report["all_pass"]:
        failed = [name for name, c in report["criteria"].items() if not c.get("pass")]
        print("FAILED CRITERIA:", failed, file=sys.stderr)
        raise SystemExit(2)
    return report


def _cmd_all(args) -> None:
    gen_args = argparse.Namespace(scale=args.scale, force=args.force)
    _cmd_generate(gen_args)
    align_args = argparse.Namespace(stem=None)
    _cmd_align(align_args)
    eval_args = argparse.Namespace(assert_pass=True)
    _cmd_evaluate(eval_args)


def _cmd_remark(args) -> None:
    from . import store
    file_name = args.file if args.file.endswith(".wav") else f"{args.file}.wav"
    store.upsert_remark(file_name, args.index, args.note)
    print(f"[remark] {file_name}#{args.index} <- {args.note!r}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="泵房巡检录音逐字词强制对齐流水线")
    sub = parser.add_subparsers(dest="command", required=True)

    p_gen = sub.add_parser("generate", help="生成确定性本地数据集")
    p_gen.add_argument("--scale", choices=["full", "dev"], default="full")
    p_gen.add_argument("--force", action="store_true", help="删除旧产物重新生成")
    p_gen.set_defaults(func=_cmd_generate)

    p_align = sub.add_parser("align", help="对齐全部（或指定）录音并汇总台账")
    p_align.add_argument("--stem", default=None)
    p_align.set_defaults(func=_cmd_align)

    p_one = sub.add_parser("align-one", help="单文件 worker（内部使用）")
    p_one.add_argument("--stem", required=True)
    p_one.set_defaults(func=_cmd_align_one)

    p_eval = sub.add_parser("evaluate", help="按验收口径计算全部指标")
    p_eval.add_argument("--assert", dest="assert_pass", action="store_true")
    p_eval.set_defaults(func=_cmd_evaluate)

    p_all = sub.add_parser("all", help="generate + align + evaluate 一键全流程")
    p_all.add_argument("--scale", choices=["full", "dev"], default="full")
    p_all.add_argument("--force", action="store_true")
    p_all.set_defaults(func=_cmd_all)

    p_remark = sub.add_parser("remark", help="写入/更新现场备注字段")
    p_remark.add_argument("--file", required=True, help="录音文件名或 stem")
    p_remark.add_argument("--index", type=int, required=True, help="字词序号")
    p_remark.add_argument("--note", required=True)
    p_remark.set_defaults(func=_cmd_remark)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    if argv is None:
        argv = sys.argv[1:]
    if not argv:
        argv = ["all"]
    args = parser.parse_args(argv)
    args.func(args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
