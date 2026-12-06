"""Command-line interface for the offline glaze workflow."""

from __future__ import annotations

import argparse
import json
import sqlite3
from pathlib import Path
from typing import Any

import numpy as np

from . import __version__
from .condition import build_condition, write_condition
from .errors import BusinessError, E_INTERNAL, E_INPUT_FILE
from .generation import vertex_records
from .io_utils import load_json, write_json
from .partial import partial_regenerate
from .pipeline import write_colors_payload, write_generation_run
from .ranking import write_ranking
from .sample_factory import SEED, STEPS, create_samples
from .shape import build_shape_constraint_field, load_mesh, write_shape_constraint_field
from .snapshots import query_snapshot, rerun_snapshot, save_snapshot
from .texture import export_texture
from .validation import build_violation_report
from .verify import verify_run


def _jsonable(value: Any) -> Any:
    if isinstance(value, np.ndarray):
        return value.tolist()
    if isinstance(value, np.generic):
        return value.item()
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    return value


def _emit(payload: Any) -> None:
    print(json.dumps(_jsonable(payload), ensure_ascii=False, indent=2))


def _read_colors(path: str | Path) -> list[list[int]]:
    payload = load_json(path)
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        if isinstance(payload.get("rgb"), list):
            return payload["rgb"]
        if isinstance(payload.get("vertices"), list):
            records = payload["vertices"]
            if records and isinstance(records[0], dict):
                return [record["rgb"] for record in records]
    raise BusinessError(
        E_INPUT_FILE, "Colors file does not contain an RGB vertex list", {"path": str(path)}
    )


def _cmd_init_samples(args: argparse.Namespace) -> dict[str, Any]:
    result = create_samples(args.root, force=args.force)
    return {"ok": True, "command": "init-samples", **result}


def _cmd_condition(args: argparse.Namespace) -> dict[str, Any]:
    condition = write_condition(args.formula, args.curve, args.out)
    return {
        "ok": True,
        "command": "condition",
        "out": str(args.out),
        "vector_length": len(condition["vector"]),
        "normalization_factor": condition["normalization_factor"],
        "base_palette_interval": condition["base_palette_interval"],
        "field_source_count": len(condition["field_sources"]),
    }


def _cmd_shape(args: argparse.Namespace) -> dict[str, Any]:
    field = write_shape_constraint_field(args.mesh, args.params, args.out)
    return {
        "ok": True,
        "command": "shape",
        "out": str(args.out),
        "summary": field["summary"],
    }


def _cmd_generate(args: argparse.Namespace) -> dict[str, Any]:
    truth_paths: dict[str, str] = {}
    if args.formula_truth:
        truth_paths["formula_truth"] = str(Path(args.formula_truth).resolve())
    if args.shape_truth:
        truth_paths["shape_truth"] = str(Path(args.shape_truth).resolve())
    result = write_generation_run(
        formula_path=args.formula,
        curve_path=args.curve,
        mesh_path=args.mesh,
        params_path=args.params,
        seed=args.seed,
        steps=args.steps,
        out_dir=args.out,
        texture_size=args.texture_size,
        candidate_id=args.candidate_id,
        truth_paths=truth_paths,
    )
    return {
        "ok": True,
        "command": "generate",
        "run_dir": result["run_dir"],
        "manifest": result["manifest"],
        "candidate_id": result["candidate_id"],
        "seed": result["seed"],
        "steps": result["steps"],
        "vertex_count": result["vertex_count"],
        "face_count": result["face_count"],
        "texture_size": result["texture_size"],
        "palette_interval": result["palette_interval"],
        "shape_violations": result["shape_violations"],
        "violation_summary": result["violation_summary"],
        "generation_log": result["generation_log"],
    }


def _cmd_validate(args: argparse.Namespace) -> dict[str, Any]:
    if args.run:
        run_dir = Path(args.run)
        manifest = load_json(run_dir / "run_manifest.json")
        mesh = load_mesh(manifest["inputs"]["mesh"])
        params = load_json(manifest["inputs"]["params"])
        colors = np.asarray(
            load_json(run_dir / manifest["files"]["colors"])["rgb"], dtype=np.int64
        )
        shape_field = build_shape_constraint_field(
            mesh, params
        )
        out_path = Path(args.out) if args.out else run_dir / "validation.json"
    else:
        if not (args.mesh and args.params and args.colors):
            raise BusinessError(
                E_INPUT_FILE,
                "validate requires either --run or --mesh/--params/--colors",
            )
        mesh = load_mesh(args.mesh)
        params = load_json(args.params)
        colors = np.asarray(_read_colors(args.colors), dtype=np.int64)
        shape_field = build_shape_constraint_field(mesh, params)
        if colors.shape != (mesh.vertex_count, 3):
            raise BusinessError(
                E_INPUT_FILE,
                "Color array shape does not match mesh vertices",
                {"expected": [mesh.vertex_count, 3], "actual": list(colors.shape)},
            )
        out_path = Path(args.out) if args.out else Path("validation.json")
    report = build_violation_report(mesh, colors, shape_field, params)
    write_json(out_path, report)
    return {
        "ok": True,
        "command": "validate",
        "out": str(out_path),
        "shape_violation_count": len(shape_field["violations"]),
        "violation_summary": report["summary"],
    }


def _cmd_rank(args: argparse.Namespace) -> dict[str, Any]:
    ranking = write_ranking(args.manifest, args.out)
    return {
        "ok": True,
        "command": "rank",
        "out": str(args.out),
        "seed": ranking["seed"],
        "steps": ranking["steps"],
        "ranking": ranking["ranking"],
        "pairwise_count": len(ranking["pairwise"]),
    }


def _partial_report(
    args: argparse.Namespace,
    report: dict[str, Any],
    violations: dict[str, Any],
    texture_info: dict[str, Any],
) -> dict[str, Any]:
    return {
        "schema": "glaze-partial-report/v1",
        "seed": int(args.seed),
        "steps": int(args.steps),
        "changed_fields": report["changed_fields"],
        "dependency_closure": report["dependency_closure"],
        "difference_report": report["difference_report"],
        "palette_intervals": {
            "base": report["base_full"]["palette_interval"],
            "new_full": report["new_full"]["palette_interval"],
        },
        "generation_log": {
            "base": report["base_full"]["logs"],
            "new_full": report["new_full"]["logs"],
            "local_closure_only": report["local_new"]["logs"],
        },
        "violation_summary": violations["summary"],
        "texture": {
            "size": texture_info["size"],
            "covered_pixel_count": texture_info["covered_pixel_count"],
        },
    }


def _cmd_partial(args: argparse.Namespace) -> dict[str, Any]:
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    base_condition = build_condition(args.base_formula, args.base_curve)
    new_condition = build_condition(args.new_formula, args.new_curve)
    mesh = load_mesh(args.mesh)
    params = load_json(args.params)
    report = partial_regenerate(
        base_condition,
        new_condition,
        mesh,
        params,
        args.seed,
        args.steps,
        topology_radius=args.topology_radius,
    )
    violations = build_violation_report(
        mesh, report["local_colors"], report["new_full"]["shape_field"], params
    )
    texture_info = export_texture(
        mesh,
        report["local_colors"],
        out_dir / "texture.png",
        out_dir / "texture_map.json",
        out_dir / "texture_samples.jsonl",
        max_size=args.texture_size,
    )
    partial_report = _partial_report(args, report, violations, texture_info)
    write_json(out_dir / "partial_regeneration.json", partial_report)
    write_json(out_dir / "regenerated_region.json", report["dependency_closure"])
    write_json(out_dir / "colors.json", write_colors_payload(report["local_colors"], mesh.vertex_count))
    write_json(
        out_dir / "vertices.json",
        {
            "schema": "glaze-vertex-output/v1",
            "vertices": vertex_records(
                {
                    **report["new_full"],
                    "colors": report["local_colors"],
                },
                mesh,
            ),
        },
    )
    write_json(out_dir / "violations.json", violations)
    write_json(out_dir / "shape_constraints.json", report["new_full"]["shape_field"])
    write_json(
        out_dir / "run_manifest.json",
        {
            "schema": "glaze-partial-run-manifest/v1",
            "seed": int(args.seed),
            "steps": int(args.steps),
            "inputs": {
                "base_formula": str(Path(args.base_formula).resolve()),
                "new_formula": str(Path(args.new_formula).resolve()),
                "base_curve": str(Path(args.base_curve).resolve()),
                "new_curve": str(Path(args.new_curve).resolve()),
                "mesh": str(Path(args.mesh).resolve()),
                "params": str(Path(args.params).resolve()),
            },
            "partial_report": "partial_regeneration.json",
            "colors": "colors.json",
            "violations": "violations.json",
            "texture": "texture.png",
            "texture_map": "texture_map.json",
        },
    )
    return {
        "ok": True,
        "command": "partial-regenerate",
        "out": str(out_dir),
        "changed_fields": report["changed_fields"],
        "dependency_closure": {
            key: report["dependency_closure"][key]
            for key in (
                "seed_vertices",
                "regenerated_vertices",
                "regenerated_faces",
                "boundary_vertices",
                "vertex_count",
                "face_count",
            )
        },
        "difference_report": report["difference_report"],
        "violation_summary": violations["summary"],
    }


def _cmd_snapshot_save(args: argparse.Namespace) -> dict[str, Any]:
    run_dir = Path(args.run)
    manifest = load_json(run_dir / "run_manifest.json")
    condition = load_json(run_dir / manifest["files"]["condition"])
    shape_field = load_json(run_dir / manifest["files"]["shape_constraints"])
    colors = load_json(run_dir / manifest["files"]["colors"])["rgb"]
    violations = load_json(run_dir / manifest["files"]["violations"])
    logs = load_json(run_dir / manifest["files"]["generation_log"])["steps_log"]
    mesh_payload = load_json(manifest["inputs"]["mesh"])
    params_payload = load_json(manifest["inputs"]["params"])
    status = save_snapshot(
        args.db,
        args.version,
        condition,
        shape_field,
        colors,
        violations,
        mesh_payload,
        params_payload,
        logs,
        manifest,
        manifest["seed"],
        manifest["steps"],
    )
    return {"ok": True, "command": "snapshot-save", **status}


def _cmd_snapshot_query(args: argparse.Namespace) -> dict[str, Any]:
    snapshot = query_snapshot(args.db, args.version)
    if args.out:
        write_json(args.out, snapshot)
        return {
            "ok": True,
            "command": "snapshot-query",
            "out": str(args.out),
            "version": snapshot["version"],
            "config_hash": snapshot["config_hash"],
            "payload_hash": snapshot["payload_hash"],
            "vertex_count": len(snapshot["colors"]),
            "event_history": snapshot["event_history"],
        }
    return {"ok": True, "command": "snapshot-query", **snapshot}


def _cmd_snapshot_rerun(args: argparse.Namespace) -> dict[str, Any]:
    snapshot = query_snapshot(args.db, args.version)
    rerun = rerun_snapshot(snapshot)
    write_json(args.out, rerun)
    return {
        "ok": bool(rerun["colors_equal"] and rerun["violations_equal"]),
        "command": "snapshot-rerun",
        "out": str(args.out),
        "version": rerun["version"],
        "seed": rerun["seed"],
        "steps": rerun["steps"],
        "colors_equal": rerun["colors_equal"],
        "violations_equal": rerun["violations_equal"],
        "color_mismatch_vertices": rerun["color_mismatch_vertices"],
    }


def _cmd_verify(args: argparse.Namespace) -> dict[str, Any]:
    truth_paths: dict[str, str] = {}
    if args.formula_truth:
        truth_paths["formula_truth"] = str(Path(args.formula_truth).resolve())
    if args.shape_truth:
        truth_paths["shape_truth"] = str(Path(args.shape_truth).resolve())
    result = verify_run(args.run, truth_paths or None)
    if args.out:
        write_json(args.out, result)
    return {"command": "verify", **result}


def _cmd_demo(args: argparse.Namespace) -> dict[str, Any]:
    samples_root = Path(args.samples)
    if not samples_root.exists():
        create_samples(samples_root)
    out_root = Path(args.out)
    out_root.mkdir(parents=True, exist_ok=True)
    manifest = load_json(samples_root / "manifest.json")
    formula_truth = str((samples_root / "truth" / "formula_truth.json").resolve())
    shape_truth = str((samples_root / "truth" / "shape_truth.json").resolve())
    first = manifest["candidates"][0]
    generated = write_generation_run(
        samples_root / first["formula"],
        samples_root / first["curve"],
        samples_root / first["mesh"],
        samples_root / first["params"],
        manifest["seed"],
        manifest["steps"],
        out_root / "trial_a",
        candidate_id=first["id"],
        truth_paths={"formula_truth": formula_truth, "shape_truth": shape_truth},
    )
    verification = verify_run(
        out_root / "trial_a",
        {"formula_truth": formula_truth, "shape_truth": shape_truth},
    )
    ranking = write_ranking(samples_root / "manifest.json", out_root / "ranking.json")
    example = manifest["partial_edit_examples"]
    formula_partial = _run_partial_from_paths(
        samples_root,
        example["formula_base"],
        example["formula_edited"],
        example["curve_base"],
        example["curve_base"],
        example["mesh"],
        example["params"],
        manifest["seed"],
        manifest["steps"],
        out_root / "partial_formula",
        args.texture_size,
    )
    curve_partial = _run_partial_from_paths(
        samples_root,
        example["formula_base"],
        example["formula_base"],
        example["curve_base"],
        example["curve_edited"],
        example["mesh"],
        example["params"],
        manifest["seed"],
        manifest["steps"],
        out_root / "partial_curve",
        args.texture_size,
    )
    db = out_root / "snapshots.sqlite"
    manifest_path = out_root / "trial_a" / "run_manifest.json"
    run_manifest = load_json(manifest_path)
    run_dir = out_root / "trial_a"
    save_status = save_snapshot(
        db,
        "v1",
        load_json(run_dir / "condition.json"),
        load_json(run_dir / "shape_constraints.json"),
        load_json(run_dir / "colors.json")["rgb"],
        load_json(run_dir / "violations.json"),
        load_json(run_manifest["inputs"]["mesh"]),
        load_json(run_manifest["inputs"]["params"]),
        load_json(run_dir / "generation_log.json")["steps_log"],
        run_manifest,
        run_manifest["seed"],
        run_manifest["steps"],
    )
    snapshot = query_snapshot(db, "v1")
    rerun = rerun_snapshot(snapshot)
    return {
        "ok": bool(
            verification["ok"]
            and formula_partial["difference_report"]["outside_bitwise_equal"]
            and curve_partial["difference_report"]["outside_bitwise_equal"]
            and rerun["colors_equal"]
            and rerun["violations_equal"]
        ),
        "command": "demo",
        "out": str(out_root),
        "samples": str(samples_root),
        "trial_a": {
            "vertex_count": generated["vertex_count"],
            "verification_ok": verification["ok"],
            "violation_summary": generated["violation_summary"],
        },
        "ranking": [
            {"id": item["id"], "score": item["score"], "degraded": item["degraded"]}
            for item in ranking["ranking"]
        ],
        "partial_formula": {
            "vertex_count": formula_partial["dependency_closure"]["vertex_count"],
            "outside_bitwise_equal": formula_partial["difference_report"]["outside_bitwise_equal"],
            "boundary_vertices": formula_partial["dependency_closure"]["boundary_vertices"],
        },
        "partial_curve": {
            "vertex_count": curve_partial["dependency_closure"]["vertex_count"],
            "outside_bitwise_equal": curve_partial["difference_report"]["outside_bitwise_equal"],
            "boundary_vertices": curve_partial["dependency_closure"]["boundary_vertices"],
        },
        "snapshot": {
            "action": save_status["action"],
            "version_changed": save_status["version_changed"],
            "colors_equal": rerun["colors_equal"],
            "violations_equal": rerun["violations_equal"],
        },
    }


def _run_partial_from_paths(
    root: Path,
    base_formula: str,
    new_formula: str,
    base_curve: str,
    new_curve: str,
    mesh: str,
    params: str,
    seed: int,
    steps: int,
    out_dir: Path,
    texture_size: int,
) -> dict[str, Any]:
    namespace = argparse.Namespace(
        base_formula=root / base_formula,
        new_formula=root / new_formula,
        base_curve=root / base_curve,
        new_curve=root / new_curve,
        mesh=root / mesh,
        params=root / params,
        seed=seed,
        steps=steps,
        out=out_dir,
        topology_radius=0,
        texture_size=texture_size,
    )
    return _partial_report_from_namespace(namespace)


def _partial_report_from_namespace(args: argparse.Namespace) -> dict[str, Any]:
    base_condition = build_condition(args.base_formula, args.base_curve)
    new_condition = build_condition(args.new_formula, args.new_curve)
    mesh = load_mesh(args.mesh)
    params = load_json(args.params)
    report = partial_regenerate(
        base_condition,
        new_condition,
        mesh,
        params,
        args.seed,
        args.steps,
        topology_radius=args.topology_radius,
    )
    violations = build_violation_report(
        mesh, report["local_colors"], report["new_full"]["shape_field"], params
    )
    texture_info = export_texture(
        mesh,
        report["local_colors"],
        Path(args.out) / "texture.png",
        Path(args.out) / "texture_map.json",
        Path(args.out) / "texture_samples.jsonl",
        max_size=args.texture_size,
    )
    Path(args.out).mkdir(parents=True, exist_ok=True)
    partial_report = _partial_report(args, report, violations, texture_info)
    write_json(Path(args.out) / "partial_regeneration.json", partial_report)
    write_json(Path(args.out) / "regenerated_region.json", report["dependency_closure"])
    write_json(
        Path(args.out) / "colors.json",
        write_colors_payload(report["local_colors"], mesh.vertex_count),
    )
    report["violations"] = violations
    report["texture_info"] = texture_info
    return report


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="glaze-tool",
        description="Offline ceramic glaze texture generation, constraint checking, ranking and snapshots.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    subparsers = parser.add_subparsers(dest="command", required=True)

    init = subparsers.add_parser("init-samples", help="create reproducible sample fixtures")
    init.add_argument("--root", default="samples")
    init.add_argument("--force", action="store_true")
    init.set_defaults(handler=_cmd_init_samples)

    condition = subparsers.add_parser("condition", help="normalize formula and firing curve")
    condition.add_argument("--formula", required=True)
    condition.add_argument("--curve", required=True)
    condition.add_argument("--out", required=True)
    condition.set_defaults(handler=_cmd_condition)

    shape = subparsers.add_parser("shape", help="build the per-vertex constraint field")
    shape.add_argument("--mesh", required=True)
    shape.add_argument("--params", required=True)
    shape.add_argument("--out", required=True)
    shape.set_defaults(handler=_cmd_shape)

    generate = subparsers.add_parser("generate", help="generate a full ceramic trial")
    generate.add_argument("--formula", required=True)
    generate.add_argument("--curve", required=True)
    generate.add_argument("--mesh", required=True)
    generate.add_argument("--params", required=True)
    generate.add_argument("--seed", type=int, default=SEED)
    generate.add_argument("--steps", type=int, default=STEPS)
    generate.add_argument("--out", required=True)
    generate.add_argument("--texture-size", type=int, default=160)
    generate.add_argument("--candidate-id")
    generate.add_argument("--formula-truth")
    generate.add_argument("--shape-truth")
    generate.set_defaults(handler=_cmd_generate)

    validate = subparsers.add_parser("validate", help="check shape and texture continuity")
    validate.add_argument("--run")
    validate.add_argument("--mesh")
    validate.add_argument("--params")
    validate.add_argument("--colors")
    validate.add_argument("--out")
    validate.set_defaults(handler=_cmd_validate)

    rank = subparsers.add_parser("rank", help="rank candidate trials by consistency")
    rank.add_argument("--manifest", required=True)
    rank.add_argument("--out", required=True)
    rank.set_defaults(handler=_cmd_rank)

    partial = subparsers.add_parser(
        "partial-regenerate", help="regenerate only the changed condition dependency closure"
    )
    partial.add_argument("--base-formula", required=True)
    partial.add_argument("--new-formula", required=True)
    partial.add_argument("--base-curve", required=True)
    partial.add_argument("--new-curve", required=True)
    partial.add_argument("--mesh", required=True)
    partial.add_argument("--params", required=True)
    partial.add_argument("--seed", type=int, default=SEED)
    partial.add_argument("--steps", type=int, default=STEPS)
    partial.add_argument("--out", required=True)
    partial.add_argument("--topology-radius", type=int, default=0)
    partial.add_argument("--texture-size", type=int, default=160)
    partial.set_defaults(handler=_cmd_partial)

    snap_save = subparsers.add_parser("snapshot-save", help="write a SQLite snapshot")
    snap_save.add_argument("--run", required=True)
    snap_save.add_argument("--db", required=True)
    snap_save.add_argument("--version", required=True)
    snap_save.set_defaults(handler=_cmd_snapshot_save)

    snap_query = subparsers.add_parser("snapshot-query", help="query a snapshot by version")
    snap_query.add_argument("--db", required=True)
    snap_query.add_argument("--version", required=True)
    snap_query.add_argument("--out")
    snap_query.set_defaults(handler=_cmd_snapshot_query)

    snap_rerun = subparsers.add_parser(
        "snapshot-rerun", help="reload a snapshot and compare a same-seed replay"
    )
    snap_rerun.add_argument("--db", required=True)
    snap_rerun.add_argument("--version", required=True)
    snap_rerun.add_argument("--out", required=True)
    snap_rerun.set_defaults(handler=_cmd_snapshot_rerun)

    verify = subparsers.add_parser("verify", help="run acceptance truth checks")
    verify.add_argument("--run", required=True)
    verify.add_argument("--formula-truth")
    verify.add_argument("--shape-truth")
    verify.add_argument("--out")
    verify.set_defaults(handler=_cmd_verify)

    demo = subparsers.add_parser("demo", help="run the complete offline acceptance demonstration")
    demo.add_argument("--samples", default="samples")
    demo.add_argument("--out", default="output/demo")
    demo.add_argument("--texture-size", type=int, default=128)
    demo.set_defaults(handler=_cmd_demo)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
        result = args.handler(args)
        if isinstance(result, dict) and "ok" not in result:
            result["ok"] = True
        _emit(result)
        return 0
    except BusinessError as exc:
        _emit(exc.as_dict())
        return 2
    except (OSError, ValueError, KeyError, sqlite3.Error) as exc:
        _emit(
            {
                "ok": False,
                "error": {
                    "code": E_INTERNAL,
                    "message": str(exc),
                    "details": {"type": type(exc).__name__},
                },
            }
        )
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

