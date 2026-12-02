"""Acceptance checks: thresholds, identity baseline, incremental/full equivalence."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np

from . import FIXED_SEED
from .generator import generate_dataset, load_dataset
from .pyramid import identity_baseline
from .snapshot import SnapshotStore, equivalence_check, load_snapshot_config


def find_snapshot_by_tag(root: Path, tag: str) -> Path | None:
    index = SnapshotStore(root / "snapshots").load_index()
    matches = [e for e in index["snapshots"] if e.get("tag") == tag]
    if not matches:
        return None
    return root / "snapshots" / matches[-1]["dir"]


def _load_json(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def verify_all(root: str | Path = ".") -> dict[str, Any]:
    root = Path(root).resolve()
    checks: list[dict[str, Any]] = []

    def add(name: str, ok: bool, detail: Any) -> None:
        checks.append({"check": name, "pass": bool(ok), "detail": detail})

    data_dir = root / "data"
    if (data_dir / "cavity_gray.png").exists():
        data = load_dataset(data_dir)
    else:
        data = generate_dataset(data_dir, seed=FIXED_SEED)
    meta_seed = data.meta.get("seed", FIXED_SEED)
    add("fixed_seed_dataset", meta_seed == FIXED_SEED,
        {"seed": meta_seed, "size": [data.cavity.shape[1], data.cavity.shape[0]]})

    s1 = find_snapshot_by_tag(root, "round1_base")
    s2 = find_snapshot_by_tag(root, "round2_incremental")
    s3 = find_snapshot_by_tag(root, "round2_full")
    add("snapshots_present", all(p is not None for p in (s1, s2, s3)),
        {"round1": str(s1), "round2_incremental": str(s2), "round2_full": str(s3)})

    if s2 is not None and s3 is not None:
        eq = equivalence_check(s2, s3, root / "reports" / "verify_equivalence.json")
        add("incremental_vs_full_pixel_exact",
            eq["uint8_pixel_exact"] and eq["differing_pixels"] == 0
            and eq["float64_max_abs_diff"] == 0.0,
            {"differing_pixels": eq["differing_pixels"],
             "max_abs_uint8_diff": eq["max_abs_uint8_diff"],
             "float64_max_abs_diff": eq["float64_max_abs_diff"],
             "conclusion": eq["conclusion"]})

    if s3 is not None:
        report = _load_json(s3 / "report.json") or {}
        metrics = report.get("metrics", {})
        acc = report.get("acceptance", {})
        add("edge_gradient_retention_threshold",
            metrics.get("edge_gradient_retention", 0.0) >= acc.get("edge_retention_min", 0.85),
            {"actual": metrics.get("edge_gradient_retention"),
             "threshold": acc.get("edge_retention_min"),
             "input_reference": metrics.get("edge_gradient_retention_input"),
             "gradient_cosine": metrics.get("edge_gradient_cosine")})
        add("flat_noise_amplification_threshold",
            metrics.get("flat_noise_amplification", 1e9) <= acc.get("flat_amp_max", 2.0),
            {"actual": metrics.get("flat_noise_amplification"),
             "threshold": acc.get("flat_amp_max"),
             "input_reference": metrics.get("flat_noise_amplification_input")})
        ident = report.get("identity_baseline", {})
        add("identity_baseline_exact",
            ident.get("exact_match") is True and ident.get("differing_pixels") == 0,
            ident)

        # Independent recomputation of the identity baseline from the delivered image.
        try:
            cfg = load_snapshot_config(s3)
            identity = identity_baseline(data.cavity, cfg.pyramid)
            add("identity_baseline_recomputed", identity["exact_match"], identity)
        except Exception as exc:  # pragma: no cover - defensive reporting
            add("identity_baseline_recomputed", False, {"error": str(exc)})

    audit = _load_json(root / "reports" / "snapshot_version_audit.json")
    add("snapshot_param_version_rejection",
        bool(audit and audit.get("stale_snapshot_rejected_for_strict_load")
             and audit.get("strict_load_refused")),
        {k: audit.get(k) for k in ("old_param_version", "new_param_version",
                                   "changed_parameter_paths", "strict_load_message")}
        if audit else None)

    if s2 is not None:
        plan = _load_json(s2 / "reuse_plan.json") or {}
        reused = plan.get("summary", {}).get("levels_filtered_reused", [])
        recomputed = plan.get("summary", {}).get("levels_filtered_recomputed", [])
        add("layer_cache_partial_reuse", len(reused) >= 1 and len(recomputed) >= 1,
            {"reused_filter_levels": reused, "recomputed_filter_levels": recomputed,
             "stale_rejected": plan.get("stale_rejected_artifacts")})

    comparison = _load_json(root / "reports" / "round_comparison.json")
    add("round_change_diff_localized",
        bool(comparison and comparison.get("differing_pixels", 0) > 0
             and comparison.get("regions_total", 0) >= 1),
        {"differing_pixels": comparison.get("differing_pixels") if comparison else None,
         "significant_pixels": (comparison or {}).get("significant_change", {}).get("significant_pixels"),
         "region_count": comparison.get("regions_total") if comparison else 0,
         "zone_change_stats": (comparison or {}).get("zone_change_stats"),
         "pixels_csv": comparison.get("pixels_csv") if comparison else None})

    acceptance_report = _load_json(root / "reports" / "acceptance_report.json")
    if acceptance_report:
        add("demo_acceptance_report_present", acceptance_report.get("accepted") is True,
            {"accepted": acceptance_report.get("accepted")})

    accepted = all(c["pass"] for c in checks)
    result = {
        "verify_schema": "cavity-bench.verify/v1",
        "root": str(root),
        "accepted": accepted,
        "checks": checks,
    }
    out = root / "reports" / "verify_result.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return result


def format_verify_console(result: dict[str, Any]) -> str:
    lines = ["=" * 72, "验收核对结果", "=" * 72]
    for check in result["checks"]:
        mark = "PASS" if check["pass"] else "FAIL"
        lines.append(f"[{mark}] {check['check']}")
        detail = check["detail"]
        if isinstance(detail, dict):
            for key in ("actual", "threshold", "differing_pixels", "conclusion",
                        "reused_filter_levels", "recomputed_filter_levels",
                        "region_count", "seed"):
                if key in detail and detail[key] is not None:
                    lines.append(f"        - {key}: {detail[key]}")
    lines.append("=" * 72)
    lines.append("总体结论: " + ("✅ 全部验收项通过" if result["accepted"] else "❌ 存在未通过项"))
    return "\n".join(lines)
