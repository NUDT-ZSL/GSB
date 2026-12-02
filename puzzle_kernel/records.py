"""推演记录装配、确定性写出与记录间逐项比对。"""
from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
from typing import Any

from . import KERNEL_RECORD_FORMAT, __version__
from .animation import check_animations
from .diagnose import diagnose_project, summarize_findings
from .engine import run_simulation
from .graph import build_graph
from .model import Project
from .paths import analyze_clues


def canonical_fingerprint(project: Project) -> str:
    payload = {
        "mechanisms": project.mechanisms,
        "clues": project.clues,
        "events": project.events,
        "scenes": project.scene_doc.get("scenes", []),
        "adjacency": project.scene_doc.get("adjacency", []),
    }
    blob = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def build_bundle(project: Project) -> dict[str, Any]:
    graph = build_graph(project)
    sim = run_simulation(project)
    clue_paths = analyze_clues(project, sim)
    diagnosis = diagnose_project(project, sim, graph)
    animation = check_animations(project, sim)
    return {
        "graph": graph.to_record(),
        "simulation": sim.to_record(),
        "clue_paths": clue_paths,
        "diagnosis": diagnosis,
        "animation": animation,
        "finding_counts": summarize_findings(diagnosis),
    }


def build_full_record(project: Project, sample_dir: str | Path, seed: int | None = None) -> dict[str, Any]:
    bundle = build_bundle(project)
    sim = bundle["simulation"]
    reachable = sorted(cid for cid, rep in bundle["clue_paths"].items() if rep["reachable"])
    unreachable = sorted(cid for cid, rep in bundle["clue_paths"].items() if not rep["reachable"])
    record = {
        "record_format": KERNEL_RECORD_FORMAT,
        "kernel_version": __version__,
        "record_kind": "full",
        "sample_dir": str(sample_dir),
        "seed": seed if seed is not None else project.seed,
        "config_fingerprint": canonical_fingerprint(project),
        "summary": {
            "mechanisms": len(project.mechanisms),
            "clues": len(project.clues),
            "events": len(project.events),
            "scenes": len(project.scenes),
            "reachable_clues": reachable,
            "unreachable_clues": unreachable,
            "fired_mechanisms": sorted(m for m, o in sim["mech_outcomes"].items() if o["fire_step"] is not None),
            "reset_mechanisms": sorted(m for m, o in sim["mech_outcomes"].items() if o["reset_step"] is not None),
            "halt_step": sim["halt"]["halt_step"],
            "stable_untriggered": sim["halt"]["stable_untriggered"],
            "finding_counts": bundle["finding_counts"],
            "animation_error_counts": bundle["animation"]["error_counts"],
        },
        "validation": {"ok": True, "errors": []},
        "dependency_graph": bundle["graph"],
        "simulation": sim,
        "clue_paths": bundle["clue_paths"],
        "diagnosis": bundle["diagnosis"],
        "animation": bundle["animation"],
    }
    return record


def write_record(path: str | Path, record: dict[str, Any]) -> Path:
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8") as handle:
        json.dump(record, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    return out


def load_record(path: str | Path) -> dict[str, Any]:
    with Path(path).open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _sig_findings(diagnosis: dict[str, Any]) -> dict[str, list[tuple[str, str]]]:
    return {
        cid: sorted((f["category"], f["edge_id"]) for f in rep.get("findings", []))
        for cid, rep in sorted(diagnosis.items())
    }


def _sig_animation(animation: dict[str, Any]) -> dict[str, Any]:
    error_sig = sorted(
        (e.get("code"), e.get("mech"), e.get("segment_id"), e.get("actual_step"), e.get("reset_step"))
        for e in animation.get("errors", [])
    )
    check_sig = sorted(
        (c.get("mech"), c.get("segment_id"), c.get("status"), c.get("code"), c.get("actual_step"))
        for c in animation.get("checks", [])
    )
    order_sig = [(o["order_index"], o["step"], o["mech"], o["segment_id"]) for o in animation.get("order", [])]
    return {"errors": error_sig, "checks": check_sig, "order": order_sig}


def compare_records(record_a: dict[str, Any], record_b: dict[str, Any]) -> list[str]:
    """逐项比对两份记录的推演结果语义字段，返回差异描述列表（空=逐项一致）。"""
    diffs: list[str] = []
    sim_a, sim_b = record_a.get("simulation", {}), record_b.get("simulation", {})

    table_a, table_b = sim_a.get("state_table", {}), sim_b.get("state_table", {})
    for mech in sorted(set(table_a) | set(table_b)):
        if table_a.get(mech) != table_b.get(mech):
            diffs.append(f"state_table[{mech}] 不一致: {table_a.get(mech)} != {table_b.get(mech)}")

    out_a, out_b = sim_a.get("mech_outcomes", {}), sim_b.get("mech_outcomes", {})
    outcome_fields = ("fire_step", "reset_step", "final_state", "hold_steps")
    for mech in sorted(set(out_a) | set(out_b)):
        for field in outcome_fields:
            va = out_a.get(mech, {}).get(field)
            vb = out_b.get(mech, {}).get(field)
            if va != vb:
                diffs.append(f"mech_outcomes[{mech}.{field}] 不一致: {va!r} != {vb!r}")

    paths_a, paths_b = record_a.get("clue_paths", {}), record_b.get("clue_paths", {})
    path_fields = ("reachable", "unlock_step", "path_length_mech", "mechanism_sequence")
    for clue in sorted(set(paths_a) | set(paths_b)):
        for field in path_fields:
            va = paths_a.get(clue, {}).get(field)
            vb = paths_b.get(clue, {}).get(field)
            if va != vb:
                diffs.append(f"clue_paths[{clue}.{field}] 不一致: {va!r} != {vb!r}")

    diag_a, diag_b = record_a.get("diagnosis", {}), record_b.get("diagnosis", {})
    sig_a = _sig_findings(diag_a)
    sig_b = _sig_findings(diag_b)
    for clue in sorted(set(sig_a) | set(sig_b)):
        if sig_a.get(clue) != sig_b.get(clue):
            diffs.append(f"diagnosis[{clue}] 归因不一致: {sig_a.get(clue)} != {sig_b.get(clue)}")

    anim_a = _sig_animation(record_a.get("animation", {}))
    anim_b = _sig_animation(record_b.get("animation", {}))
    if anim_a != anim_b:
        for key in anim_a:
            if anim_a[key] != anim_b[key]:
                diffs.append(f"animation.{key} 不一致")
                break

    return diffs


def overlay_coverage(base_record: dict[str, Any], full_record: dict[str, Any],
                     cov_mechs: list[str], cov_clues: list[str]) -> dict[str, Any]:
    """以基线记录为底，用全量结果覆盖受影响节点片段，构造增量合并记录。"""
    merged = copy.deepcopy(base_record)
    merged["record_kind"] = "incremental_merged"
    base_sim = merged.setdefault("simulation", {})
    full_sim = full_record["simulation"]
    for mech in cov_mechs:
        base_sim.setdefault("state_table", {})[mech] = full_sim["state_table"][mech]
        base_sim.setdefault("mech_outcomes", {})[mech] = copy.deepcopy(full_sim["mech_outcomes"][mech])
    for clue in cov_clues:
        acq = full_sim.get("clue_first_acq", {}).get(clue)
        if acq is not None:
            base_sim.setdefault("clue_first_acq", {})[clue] = copy.deepcopy(acq)
        else:
            base_sim.setdefault("clue_first_acq", {}).pop(clue, None)
        merged.setdefault("clue_paths", {})[clue] = copy.deepcopy(full_record["clue_paths"][clue])
        merged.setdefault("diagnosis", {})[clue] = copy.deepcopy(full_record["diagnosis"][clue])
    # 动画核验是派生分析且覆盖机关（如 M01 复位规则）会改变其错序结论，整体以全量派生结果合并
    merged["animation"] = copy.deepcopy(full_record["animation"])
    return merged
