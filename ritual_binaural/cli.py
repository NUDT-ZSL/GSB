"""仓库内命令行入口：generate / validate / render / update-material / verify-snapshot / acceptance。"""

from __future__ import annotations

import argparse
import json
import sys
import traceback
from pathlib import Path
from typing import Any

from . import __version__
from .errors import BusinessError
from .generator import generate_dataset
from .schema import apply_material_override, load_events, load_room
from .snapshot import read_snapshot, validate_snapshot_against_room


def _print_json(payload: dict[str, Any], stream=sys.stdout) -> None:
    stream.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")


def _default_paths() -> dict[str, Path]:
    root = Path.cwd()
    return {
        "room": root / "data" / "room.json",
        "events": root / "data" / "events.json",
        "tracks": root / "data" / "tracks",
        "out": root / "output",
    }


def _cmd_generate(args: argparse.Namespace) -> int:
    manifest = generate_dataset(args.out, seed=args.seed)
    _print_json({"ok": True, "command": "generate", "out": str(Path(args.out).resolve()),
                 "seed": args.seed, "tracks": list(manifest["tracks"].keys())})
    return 0


def _cmd_validate(args: argparse.Namespace) -> int:
    room = load_room(args.room)
    events = load_events(args.events, room, args.tracks)
    from .schema import verify_all_track_rates

    rates = verify_all_track_rates(room, args.tracks)
    reflections_summary = {}
    from .geometry import enumerate_reflections

    for source in room.sources:
        refs = enumerate_reflections(room, source)
        reflections_summary[source.source_id] = {
            "total_paths": len(refs),
            "orders": sorted({r.order for r in refs}),
            "max_delay_ms": round(max(r.delay_s for r in refs) * 1000.0, 3),
        }
    _print_json({
        "ok": True,
        "command": "validate",
        "room_fingerprint": room.fingerprint(),
        "material_version": room.material_version_hash(),
        "sample_rate": room.sample_rate,
        "track_rates": rates,
        "event_count": len(events),
        "source_count": len(room.sources),
        "reflection_summary": reflections_summary,
    })
    return 0


def _cmd_render(args: argparse.Namespace) -> int:
    room = load_room(args.room)
    events = load_events(args.events, room, args.tracks)
    from .pipeline import run_full_render

    report = run_full_render(room, events, args.tracks, args.out, snapshot_seq=args.snapshot_seq)
    gm = report["global_metrics"]
    _print_json({
        "ok": True,
        "command": "render",
        "out": str(Path(args.out).resolve()),
        "room_fingerprint": report["room"]["fingerprint"],
        "material_version": report["room"]["material_version"],
        "binaural_wav": report["outputs"]["binaural_wav"],
        "diagnostics_json": report["outputs"]["diagnostics_json"],
        "diagnostics_md": report["outputs"]["diagnostics_md"],
        "snapshot": report["outputs"].get("snapshot"),
        "channel_correlation": gm["binaural_channel_correlation"],
        "energy_shares_attributed": gm["energy"]["attributed_shares"],
        "source_azimuths": {s["source_id"]: s["azimuth_deg"] for s in report["sources"]},
    })
    return 0


def _cmd_update_material(args: argparse.Namespace) -> int:
    base_room = load_room(args.room)
    from .pipeline import find_latest_snapshot, run_incremental_update

    prev_snapshot_path = find_latest_snapshot(args.prev_out)
    prev_snapshot = read_snapshot(prev_snapshot_path)
    validate_snapshot_against_room(prev_snapshot, base_room)
    edited_room, edit_info = apply_material_override(base_room, args.override)
    events = load_events(args.events, edited_room, args.tracks)
    report = run_incremental_update(
        edited_room, edit_info, events, args.tracks,
        prev_out_dir=args.prev_out, out_dir=args.out, snapshot_seq=args.seq,
    )
    inc = report["incremental"]
    _print_json({
        "ok": True,
        "command": "update-material",
        "out": str(Path(args.out).resolve()),
        "new_room_fingerprint": report["room"]["fingerprint"],
        "new_material_version": report["room"]["material_version"],
        "changed_surfaces": inc["changed_surfaces"],
        "affected_sources": inc["affected_sources"],
        "unaffected_sources": inc["unaffected_sources"],
        "binaural_wav": report["outputs"]["binaural_wav"],
        "incremental_report": report["outputs"]["incremental_report_json"],
        "snapshot": report["outputs"].get("snapshot"),
        "energy_shares_attributed": report["global_metrics"]["energy"]["attributed_shares"],
    })
    return 0


def _cmd_verify_snapshot(args: argparse.Namespace) -> int:
    room = load_room(args.room)
    snapshot = read_snapshot(args.snapshot)
    checks = validate_snapshot_against_room(snapshot, room)
    _print_json({"ok": True, "command": "verify-snapshot", "checks": checks})
    return 0


def _cmd_acceptance(args: argparse.Namespace) -> int:
    from .acceptance import run_acceptance

    report = run_acceptance(root=Path(args.root).resolve(), work_dir=Path(args.work_dir))
    _print_json({
        "ok": report["all_passed"],
        "command": "acceptance",
        "report_path": report["report_path"],
        "passed": report["passed_count"],
        "failed": report["failed_count"],
        "checks": [{"name": c["name"], "ok": c["ok"], "detail": c.get("detail", "")}
                   for c in report["checks"] if not c["ok"] or args.verbose],
    })
    return 0 if report["all_passed"] else 1


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="render_ritual.py",
        description="祠堂仪式多轨干声 -> 镜像声源双耳渲染、诊断与材质增量重算",
    )
    p.add_argument("--version", action="version", version=f"ritual-binaural {__version__}")
    sub = p.add_subparsers(dest="command", required=True)

    d = sub.add_parser("generate", help="用固定种子生成房间/事件/干声题面数据")
    d.add_argument("--out", default="data", help="数据目录（默认 data）")
    d.add_argument("--seed", type=int, default=20261205)
    d.set_defaults(func=_cmd_generate)

    v = sub.add_parser("validate", help="校验房间、材质、坐标与采样率")
    v.add_argument("--room", default="data/room.json")
    v.add_argument("--events", default="data/events.json")
    v.add_argument("--tracks", default="data/tracks")
    v.set_defaults(func=_cmd_validate)

    r = sub.add_parser("render", help="全量渲染双耳音频与诊断/快照")
    r.add_argument("--room", default="data/room.json")
    r.add_argument("--events", default="data/events.json")
    r.add_argument("--tracks", default="data/tracks")
    r.add_argument("--out", default="output")
    r.add_argument("--snapshot-seq", type=int, default=1)
    r.set_defaults(func=_cmd_render)

    u = sub.add_parser("update-material", help="修改某面材质系数后的增量重算")
    u.add_argument("--room", default="data/room.json")
    u.add_argument("--override", required=True, help="材质修改 JSON（surfaces/materials 局部覆盖）")
    u.add_argument("--events", default="data/events.json")
    u.add_argument("--tracks", default="data/tracks")
    u.add_argument("--prev-out", default="output", help="上一次全量运行输出目录（含 sources/ 与 snapshots/）")
    u.add_argument("--out", default="output/run_material_update")
    u.add_argument("--seq", type=int, default=None, help="新快照序号（默认上一快照+1）")
    u.set_defaults(func=_cmd_update_material)

    s = sub.add_parser("verify-snapshot", help="载入快照并校验参数指纹/材质版本")
    s.add_argument("--snapshot", required=True)
    s.add_argument("--room", default="data/room.json")
    s.set_defaults(func=_cmd_verify_snapshot)

    a = sub.add_parser("acceptance", help="运行端到端验收并写出 output/acceptance_report.json")
    a.add_argument("--root", default=".")
    a.add_argument("--work-dir", default="output/acceptance_work")
    a.add_argument("--verbose", action="store_true")
    a.set_defaults(func=_cmd_acceptance)
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except BusinessError as exc:
        _print_json(exc.to_dict(), stream=sys.stderr)
        return exc.exit_code
    except FileNotFoundError as exc:
        err = BusinessError("E_OUTPUT_MISSING", str(exc), {"path": str(exc.filename or "")})
        _print_json(err.to_dict(), stream=sys.stderr)
        return err.exit_code
    except Exception as exc:  # noqa: BLE001 - CLI 顶层兜底，输出结构化错误
        _print_json(
            {"ok": False, "error": {"code": "E_INTERNAL", "message": f"未预期错误: {exc}",
                                     "trace": traceback.format_exc(limit=3)}},
            stream=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
