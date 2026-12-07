"""命令行入口：generate / run / rerun / query / list / align。"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from . import __version__
from .config import PipelineConfig
from .database import MotionDB
from .errors import MotionReplayError
from .pipeline import rerun_from_snapshot, run_pipeline
from .sample_gen import SAMPLE_SEED, generate_sample
from .textparse import parse_action_text


def _print_json(payload: Any, stream=sys.stdout) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2), file=stream)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m motion_replay",
        description="动捕标记轨迹 + 动作文本 -> 可回放骨骼动画与越限/滑步/偏差诊断 + SQLite 快照重放",
    )
    parser.add_argument("--version", action="version", version=f"motion_replay {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_gen = sub.add_parser("generate", help="按固定种子生成确定性样本（骨架/标记/文本/真值）")
    p_gen.add_argument("--data", default="data/sample_jump", help="样本输出目录")
    p_gen.add_argument("--seed", type=int, default=SAMPLE_SEED)
    p_gen.add_argument("--frames", type=int, default=120)

    p_run = sub.add_parser("run", help="执行完整流水线并写产物与 SQLite")
    p_run.add_argument("--data", default="data/sample_jump")
    p_run.add_argument("--db", default="motion_replay.db")
    p_run.add_argument("--out", default="output")
    p_run.add_argument("--record-id", default=None)
    p_run.add_argument("--seed", type=int, default=None)
    p_run.add_argument("--gen-steps", type=int, default=None)
    p_run.add_argument("--text", default=None, help="覆盖动作文本文件路径（用于对照场景）")
    p_run.add_argument("--no-db", action="store_true", help="只算不写库")
    p_run.add_argument("--note", default=None)
    p_run.add_argument("--dev-threshold", type=float, default=None)
    p_run.add_argument("--dev-window", type=int, default=None)
    p_run.add_argument("--dev-min-run", type=int, default=None)
    p_run.add_argument("--noise-accel-thr", type=float, default=None)
    p_run.add_argument("--noise-len-dev-thr", type=float, default=None)
    p_run.add_argument("--contact-height", type=float, default=None)
    p_run.add_argument("--slip-speed", type=float, default=None)
    p_run.add_argument("--slip-window-disp", type=float, default=None)
    p_run.add_argument("--latent-gain", type=float, default=None)
    p_run.add_argument("--follow-rate", type=float, default=None)
    p_run.add_argument("--max-step-deg", type=float, default=None)
    p_run.add_argument("--set", dest="set_overrides", action="append", default=[],
                       help="任意 PipelineConfig 字段覆盖，形如 key=value，可重复")

    p_rerun = sub.add_parser("rerun", help="按快照重跑并逐字段核对")
    p_rerun.add_argument("--snapshot", required=True, help="snapshot_id")
    p_rerun.add_argument("--db", default="motion_replay.db")
    p_rerun.add_argument("--out", default="output")

    p_query = sub.add_parser("query", help="按记录号/版本回读 SQLite")
    p_query.add_argument("--record-id", required=True)
    p_query.add_argument("--version", type=int, default=None)
    p_query.add_argument("--db", default="motion_replay.db")
    p_query.add_argument("--frame", type=int, default=None, help="回读指定帧逐关节旋转")
    p_query.add_argument("--show", choices=["summary", "violations", "slips", "issues", "all"],
                         default="summary")

    p_list = sub.add_parser("list", help="列出库内记录版本与快照")
    p_list.add_argument("--db", default="motion_replay.db")

    p_align = sub.add_parser("align", help="只解析动作文本并输出阶段/告警/条件向量信息")
    p_align.add_argument("--text", required=True)
    p_align.add_argument("--frames", type=int, default=120)

    return parser


def _config_from_args(args: argparse.Namespace, data_dir: Path) -> PipelineConfig:
    config_path = data_dir / "run_config.json"
    if config_path.exists():
        config = PipelineConfig.from_dict(json.loads(config_path.read_text(encoding="utf-8")))
    else:
        config = PipelineConfig()
    overrides: dict[str, Any] = {}
    for key in (
        "record_id", "seed", "gen_steps", "dev_threshold_m", "dev_window", "dev_min_run",
        "noise_accel_thr_m", "noise_seg_len_dev_thr", "contact_height_m",
        "slip_speed_m_per_frame", "slip_window_disp_m", "latent_gain", "follow_rate",
        "max_step_deg",
    ):
        arg_name = key if key != "record_id" else "record_id"
        value = getattr(args, arg_name, None)
        if value is not None:
            overrides[key] = value
    if args.dev_threshold is not None:
        overrides["dev_threshold_m"] = args.dev_threshold
    if args.dev_window is not None:
        overrides["dev_window"] = args.dev_window
    if args.dev_min_run is not None:
        overrides["dev_min_run"] = args.dev_min_run
    if args.noise_accel_thr is not None:
        overrides["noise_accel_thr_m"] = args.noise_accel_thr
    if args.noise_len_dev_thr is not None:
        overrides["noise_seg_len_dev_thr"] = args.noise_len_dev_thr
    if args.contact_height is not None:
        overrides["contact_height_m"] = args.contact_height
    if args.slip_speed is not None:
        overrides["slip_speed_m_per_frame"] = args.slip_speed
    if args.slip_window_disp is not None:
        overrides["slip_window_disp_m"] = args.slip_window_disp
    for item in args.set_overrides:
        if "=" not in item:
            raise SystemExit(f"--set 覆盖必须是 key=value 形式: {item}")
        key, raw = item.split("=", 1)
        key = key.strip()
        field = PipelineConfig.__dataclass_fields__.get(key)  # type: ignore[attr-defined]
        if field is None:
            raise SystemExit(f"未知配置字段: {key}")
        current = getattr(config, key)
        if isinstance(current, bool):
            value: Any = raw.strip().lower() in ("1", "true", "yes", "on")
        elif isinstance(current, int) and not isinstance(current, bool):
            value = int(raw)
        elif isinstance(current, float):
            value = float(raw)
        else:
            value = raw
        overrides[key] = value
    if overrides:
        config = config.with_overrides(overrides)
    config.db_path = args.db
    return config


def cmd_generate(args: argparse.Namespace) -> int:
    paths, truth = generate_sample(args.data, seed=args.seed, num_frames=args.frames)
    _print_json(
        {
            "ok": True,
            "command": "generate",
            "data_dir": str(paths.data_dir.resolve()),
            "seed": truth["seed"],
            "num_frames": truth["num_frames"],
            "files": {
                "skeleton": str(paths.skeleton),
                "markers": str(paths.markers),
                "text": str(paths.text),
                "config": str(paths.config),
                "ground_truth": str(paths.ground_truth),
            },
            "embedded_truth": {
                "stage_boundaries": truth["stage_boundaries"],
                "occlusions": truth["occlusions"],
                "injected_oob": truth["injected_oob"],
                "injected_slip_frames": truth["injected_slip"]["frames"],
                "injected_noise_markers": [n["marker"] for n in truth["injected_noise"]],
            },
        }
    )
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    data_dir = Path(args.data)
    config = _config_from_args(args, data_dir)
    text_override = None
    if args.text:
        text_override = Path(args.text).read_text(encoding="utf-8")

    db = None if args.no_db else MotionDB(args.db)
    try:
        result = run_pipeline(
            data_dir,
            config,
            text_override=text_override,
            db=db,
            persist=db is not None,
            out_dir=args.out,
            note=args.note,
        )
    finally:
        if db is not None:
            db.close()

    summary = result.bundle["diagnosis_summary"]
    _print_json(
        {
            "ok": True,
            "command": "run",
            "record_id": config.record_id,
            "version": result.version,
            "snapshot_id": result.snapshot["snapshot_id"],
            "result_hash": result.result_hash,
            "db_path": str(Path(args.db).resolve()) if db is not None else None,
            "out_dir": str(Path(args.out).resolve()),
            "counts": {
                "frames": result.bundle["inputs"]["marker_frame_count"],
                "joints": len(result.pose.joint_ids),
                "latent_steps": len(result.pose.latent_summary),
                "alignment_warnings": summary["alignment_warning_count"],
                "occlusion_issues": summary["occlusion_count"],
                "noise_issues": summary["noise_count"],
                "violations": summary["violation_count"],
                "slips": summary["slip_count"],
                "deviation_intervals": summary["deviation_interval_count"],
            },
            "attribution": {
                "violations": summary["violation_attribution"],
                "slips": summary["slip_attribution"],
                "deviation": summary["deviation_attribution"],
            },
        }
    )
    return 0


def cmd_rerun(args: argparse.Namespace) -> int:
    with MotionDB(args.db) as db:
        report = rerun_from_snapshot(db, args.snapshot, out_dir=args.out)
    _print_json({"ok": report["match"], "command": "rerun", **report})
    return 0 if report["match"] else 7


def cmd_query(args: argparse.Namespace) -> int:
    with MotionDB(args.db) as db:
        record, hit_version = db.get_record(args.record_id, args.version)
        versions = db.record_versions(args.record_id)
        payload: dict[str, Any] = {
            "ok": True,
            "command": "query",
            "record_id": args.record_id,
            "requested_version": args.version,
            "hit_version": hit_version,
            "version_indicator": (
                f"本次查询命中记录 {args.record_id} 的版本 v{hit_version}"
                + ("（指定版本）" if args.version is not None else "（最新版本）")
                + f"；库内共有版本 {versions}"
            ),
            "available_versions": versions,
            "created_at": record["created_at"],
            "snapshot_id": record["snapshot_id"],
            "result_hash": record["result_hash"],
            "db_path": str(db.path.resolve()),
        }
        if args.frame is not None:
            payload["frame_pose"] = db.read_pose_frame(
                args.record_id, hit_version, args.frame
            )
        if args.show in ("violations", "all"):
            payload["violations"] = db.list_violations(args.record_id, hit_version)
        if args.show in ("slips", "all"):
            payload["slips"] = db.list_slips(args.record_id, hit_version)
        if args.show in ("issues", "all"):
            rows = db.conn.execute(
                "SELECT issue_id, kind, frame, marker, gap_length, accel_mag_m_per_frame2, seg_len_dev "
                "FROM marker_issues WHERE record_id=? AND version=? ORDER BY seq",
                (args.record_id, hit_version),
            ).fetchall()
            payload["marker_issues"] = [dict(r) for r in rows]
        _print_json(payload)
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    with MotionDB(args.db) as db:
        records = db.list_records()
        snapshots = [dict(r) for r in db.conn.execute(
            "SELECT snapshot_id, record_id, version, seed, gen_steps, skeleton_version, created_at "
            "FROM snapshots ORDER BY created_at"
        ).fetchall()]
    _print_json({"ok": True, "command": "list", "db_path": str(Path(args.db).resolve()),
                 "records": records, "snapshots": snapshots})
    return 0


def cmd_align(args: argparse.Namespace) -> int:
    text = Path(args.text).read_text(encoding="utf-8")
    alignment = parse_action_text(text, args.frames)
    matrix = alignment.condition_matrix(args.frames)
    _print_json(
        {
            "ok": True,
            "command": "align",
            "text_hash": alignment.text_hash,
            "condition_dim": matrix.shape[1],
            "condition_matrix_shape": list(matrix.shape),
            "stages": [s.to_dict() for s in alignment.stages],
            "warnings": [w.to_dict() for w in alignment.warnings],
            "condition_summary": alignment.condition_summary(),
        }
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "generate":
            return cmd_generate(args)
        if args.command == "run":
            return cmd_run(args)
        if args.command == "rerun":
            return cmd_rerun(args)
        if args.command == "query":
            return cmd_query(args)
        if args.command == "list":
            return cmd_list(args)
        if args.command == "align":
            return cmd_align(args)
        parser.error(f"未知命令: {args.command}")
    except MotionReplayError as exc:
        _print_json(exc.to_dict(), stream=sys.stderr)
        return exc.exit_code
    except BrokenPipeError:
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
