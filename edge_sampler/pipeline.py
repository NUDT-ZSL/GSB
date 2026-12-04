"""端到端采样裁决与守恒比对流水线编排。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .acceptance import run_acceptance
from .allocation import allocate_all
from .burst_trace import build_burst_recovery
from .constants import SCHEMA_REPORT
from .diagnose import diagnose
from .hierarchy import build_hierarchy_and_arbitrate
from .io_utils import (
    PROJECT_ROOT,
    dump_json,
    dump_jsonl,
    load_json,
    load_jsonl,
    resolve_path,
)
from .layering import build_cell_stats
from .reconcile import reconcile_all, reconcile_legacy_uniform
from .registry import load_registry
from .report import build_diagnostic_view, collect_findings, count_findings, render_markdown
from .sampling import apply_sampling
from .snapshots import build_snapshot, next_version, save_snapshot

DEFAULT_CONFIG_PATH = PROJECT_ROOT / "config" / "sampling_config.json"


def load_config(config_path: str | Path | None = None) -> dict[str, Any]:
    path = Path(config_path) if config_path else DEFAULT_CONFIG_PATH
    config = load_json(path)
    config["_config_path"] = str(path.resolve())
    return config


def _resolve_config_paths(config: dict[str, Any], overrides: dict[str, str | Path | None] | None = None) -> dict[str, Path]:
    paths_cfg = config.get("paths", {})
    config_base = Path(config.get("_config_path", DEFAULT_CONFIG_PATH)).parent.parent
    overrides = overrides or {}
    resolved = {
        "events": resolve_path(overrides.get("events") or paths_cfg.get("events", "data/edge_events.jsonl"), config_base),
        "manifest": resolve_path(
            overrides.get("manifest") or paths_cfg.get("manifest", "data/edge_stream_manifest.json"), config_base
        ),
        "sites": resolve_path(overrides.get("sites") or paths_cfg.get("sites", "data/sites.json"), config_base),
        "out_dir": resolve_path(overrides.get("out_dir") or paths_cfg.get("out_dir", "outputs"), PROJECT_ROOT),
        "snapshot_dir": resolve_path(
            overrides.get("snapshot_dir") or paths_cfg.get("snapshot_dir", "outputs/snapshots"), PROJECT_ROOT
        ),
    }
    return resolved


def run_pipeline(
    config: dict[str, Any] | str | Path | None = None,
    *,
    path_overrides: dict[str, str | Path | None] | None = None,
    snapshot_version: int | None = None,
    tag: str = "default-adaptive",
    write_snapshot: bool = True,
) -> dict[str, Any]:
    if not isinstance(config, dict):
        config = load_config(config)
    paths = _resolve_config_paths(config, path_overrides)
    out_dir = paths["out_dir"]
    snapshot_dir = paths["snapshot_dir"]
    out_dir.mkdir(parents=True, exist_ok=True)

    # 1. 读取登记表与事件流、构造器真值清单
    sites_payload = load_json(paths["sites"])
    sites, site_findings = load_registry(sites_payload)
    events = load_jsonl(paths["events"])
    manifest = load_json(paths["manifest"])

    # 2. 分层依据统计
    cells, cell_events, unknown_findings = build_cell_stats(events, sites, config)

    # 3. 预算约束下的采样率分配
    allocations, budget_findings = allocate_all(sites, cells, config)

    # 4. 层级依赖与冲突仲裁
    hierarchy_result = build_hierarchy_and_arbitrate(sites, allocations, cells, config)
    final_strides = hierarchy_result["final_strides"]
    inheritance = hierarchy_result["inheritance"]

    # 5. 执行抽样并落盘保留事件
    retained_records, sampling_ledger = apply_sampling(cell_events, final_strides)
    dump_jsonl(out_dir / "retained_events.jsonl", retained_records)

    # 6. 折算与守恒比对（自适应方案 + 统一低采样基线对照）
    reconciliation = reconcile_all(cells, cell_events, final_strides, config)
    legacy_stride = int(config.get("reconcile", {}).get("legacy_uniform_stride", 10))
    tolerance = float(config.get("reconcile", {}).get("relative_tolerance", 0.10))
    legacy_recon = reconcile_legacy_uniform(cells, cell_events, legacy_stride, tolerance)

    # 7. 触发回查与诊断
    diag_result = diagnose(
        sites=sites,
        cells=cells,
        cell_events=cell_events,
        recon=reconciliation,
        allocations=allocations,
        hierarchy_result=hierarchy_result,
        episodes=manifest.get("burst_episodes", []),
        config=config,
    )

    # 8. 汇总发现与不可重建清单
    findings = collect_findings(
        site_findings,
        unknown_findings,
        budget_findings,
        hierarchy_result["arb_findings"],
        diag_result["diag_findings"],
    )
    diag_cell_index: dict[str, dict[str, Any]] = {}
    for site_diag in diag_result["site_diagnostics"].values():
        for cell_diag in site_diag["cells"]:
            diag_cell_index[f"{cell_diag['site_id']}|{cell_diag['type']}"] = cell_diag

    unreconstructable: list[dict[str, Any]] = []
    for row in reconciliation:
        if row["reconstructable"]:
            continue
        key = f"{row['site_id']}|{row['type']}"
        diag_cell = diag_cell_index.get(key, {})
        unreconstructable.append(
            {
                "site_id": row["site_id"],
                "type": row["type"],
                "original_count": row["original_count"],
                "final_stride": row["stride"],
                "kept_count": row["kept_count"],
                "deviation": row["deviation"],
                "relative_deviation": row["relative_deviation"],
                "tolerance_rel": row["tolerance_rel"],
                "gate_basis": row["gate_basis"],
                "anchor_event": row.get("anchor_event"),
                "anchor_covered": row.get("anchor_covered"),
                "trigger_kept_ratio": row.get("trigger_kept_ratio"),
                "trace": diag_cell.get("trace"),
                "recommendations": diag_cell.get("recommendations", []),
                "e_diag_site": bool(diag_cell.get("no_feasible_adjustment")
                                   and diag_result["site_diagnostics"].get(row["site_id"], {}).get("e_diag")),
            }
        )
    unreconstructable.sort(key=lambda item: (item["site_id"], item["type"]))

    legacy_failures = [
        {
            "site_id": row["site_id"],
            "type": row["type"],
            "original_count": row["original_count"],
            "stride": row["stride"],
            "kept_count": row["kept_count"],
            "deviation": row["deviation"],
            "relative_deviation": row["relative_deviation"],
            "anchor_covered": row.get("anchor_covered"),
            "trigger_kept_ratio": row.get("trigger_kept_ratio"),
        }
        for row in legacy_recon
        if not row["reconstructable"]
    ]
    legacy_burst_misses = [
        {
            "site_id": row["site_id"],
            "type": row["type"],
            "anchor_event": row.get("anchor_event"),
            "anchor_covered": row.get("anchor_covered"),
            "trigger_kept_ratio": row.get("trigger_kept_ratio"),
        }
        for row in legacy_recon
        if row.get("anchor_event") and row.get("anchor_covered") is False
    ]
    legacy_report = {
        "scheme": "legacy_uniform_low_rate",
        "uniform_stride": legacy_stride,
        "tolerance_rel": tolerance,
        "failure_count": len(legacy_failures),
        "burst_anchor_miss_count": len(legacy_burst_misses),
        "failures": sorted(legacy_failures, key=lambda x: (-x["relative_deviation"], x["site_id"], x["type"])),
        "burst_anchor_misses": sorted(legacy_burst_misses, key=lambda x: (x["site_id"], x["type"])),
        "cells": [
            {
                "site_id": r["site_id"],
                "type": r["type"],
                "original_count": r["original_count"],
                "kept_count": r["kept_count"],
                "deviation": r["deviation"],
                "relative_deviation": r["relative_deviation"],
                "reconstructable": r["reconstructable"],
                "anchor_covered": r.get("anchor_covered"),
                "trigger_kept_ratio": r.get("trigger_kept_ratio"),
            }
            for r in sorted(legacy_recon, key=lambda r: (r["site_id"], r["type"]))
        ],
    }
    dump_json(out_dir / "legacy_comparison.json", legacy_report)

    burst_recovery = build_burst_recovery(
        manifest.get("burst_episodes", []), cell_events, final_strides, legacy_stride
    )
    dump_json(out_dir / "burst_recovery.json", burst_recovery)

    # 9. 组装逐单元诊断视图记录
    cell_stat_index = {f"{c['site_id']}|{c['type']}": c for c in cells}
    recon_index = {f"{r['site_id']}|{r['type']}": r for r in reconciliation}
    cell_records: list[dict[str, Any]] = []
    for cell in sorted(cells, key=lambda c: (c["site_id"], c["type"])):
        key = f"{cell['site_id']}|{cell['type']}"
        allocation = allocations[cell["site_id"]]["cells"][cell["type"]]
        recon_row = recon_index[key]
        arb_record = inheritance.get(key)
        diag_cell = diag_cell_index.get(key)
        record = {
            "site_id": cell["site_id"],
            "type": cell["type"],
            "event_count": cell["event_count"],
            "baseline_count": cell["baseline_count"],
            "window_count": cell["window_count"],
            "baseline_rate_per_min": cell["baseline_rate_per_min"],
            "window_rate_per_min": cell["window_rate_per_min"],
            "registered_baseline_rate_per_min": cell["registered_baseline_rate_per_min"],
            "surge_ratio": cell["surge_ratio"],
            "surge_capped": cell["surge_capped"],
            "zero_sample": cell["zero_sample"],
            "error_density": cell["error_density"],
            "window_error_density": cell["window_error_density"],
            "peak_cluster": cell["peak_cluster"],
            "desired_stride": allocation["desired_stride"],
            "allocated_stride": allocation["allocated_stride"],
            "final_stride": int(final_strides[key]),
            "triggers": allocation["triggers"],
            "budget_downgraded": allocation["budget_downgraded"],
            "downgrade_steps": allocation["downgrade_steps"],
            "budget_effective": allocations[cell["site_id"]]["budget_effective"],
            "arbitration": arb_record,
            "original_count": recon_row["original_count"],
            "kept_count": recon_row["kept_count"],
            "discarded_count": recon_row["discarded_count"],
            "expansion_total": recon_row["expansion_total"],
            "residual_correction": recon_row["residual_correction"],
            "reconstructed_total": recon_row["reconstructed_total"],
            "deviation": recon_row["deviation"],
            "relative_deviation": recon_row["relative_deviation"],
            "corrected_deviation": recon_row["corrected_deviation"],
            "reconstructable": recon_row["reconstructable"],
            "anchor_event": recon_row.get("anchor_event"),
            "anchor_covered": recon_row.get("anchor_covered"),
            "trigger_kept_ratio": recon_row.get("trigger_kept_ratio"),
            "trace": (diag_cell or {}).get("trace"),
            "recommendations": (diag_cell or {}).get("recommendations", []),
            "no_feasible_adjustment": (diag_cell or {}).get("no_feasible_adjustment", False),
        }
        cell_records.append(record)

    summary = {
        "seed": int(manifest.get("seed", config.get("seed", 0))),
        "tag": tag,
        "site_count": len(sites),
        "cell_count": len(cells),
        "total_events": int(manifest.get("total_events", len(events))),
        "retained_events": len(retained_records),
        "tolerance_rel": tolerance,
        "gate_basis": config.get("reconcile", {}).get("gate_basis", "expansion"),
        "legacy_uniform_stride": legacy_stride,
        "unreconstructable_count": len(unreconstructable),
        "arb_conflict_count": len(hierarchy_result["arbitrations"]),
        "budget_downgraded_cell_count": sum(
            1 for a in allocations.values()
            for d in a["cells"].values() if d["budget_downgraded"]
        ),
        "e_diag_site_count": len(diag_result["diag_findings"]),
        "finding_counts": count_findings(findings),
    }

    view = build_diagnostic_view(
        sites=sites,
        cell_records=cell_records,
        hierarchy_result=hierarchy_result,
        diag_result=diag_result,
        findings=findings,
        summary=summary,
    )
    dump_json(out_dir / "diagnostic_view.json", view)
    (out_dir / "diagnostic_view.md").write_text(
        render_markdown(view, burst_recovery=burst_recovery), encoding="utf-8"
    )
    dump_json(out_dir / "unreconstructable.json", {"tolerance_rel": tolerance,
                                                   "gate_basis": summary["gate_basis"],
                                                   "items": unreconstructable})
    dump_json(out_dir / "findings.json", {"counts": count_findings(findings), "findings": findings})

    # 10. 验收核对（构造器真值 + 台账恒等式 + 可回溯）
    acceptance = run_acceptance(
        manifest=manifest,
        events=events,
        retained=retained_records,
        reconciliation=reconciliation,
        unreconstructable=unreconstructable,
    )
    dump_json(out_dir / "acceptance_report.json", acceptance)

    # 11. 递增版本快照
    snapshot_info: dict[str, Any] | None = None
    if write_snapshot:
        version = snapshot_version or next_version(snapshot_dir)
        snapshot_cells = [
            {
                "site_id": r["site_id"],
                "type": r["type"],
                "desired_stride": r["desired_stride"],
                "allocated_stride": r["allocated_stride"],
                "final_stride": r["final_stride"],
                "original_count": r["original_count"],
                "kept_count": r["kept_count"],
                "deviation": r["deviation"],
                "relative_deviation": r["relative_deviation"],
                "reconstructable": r["reconstructable"],
                "inherited_from": (r["arbitration"] or {}).get("inherited_from"),
                "arbitration_direction": (r["arbitration"] or {}).get("direction"),
            }
            for r in cell_records
        ]
        snapshot = build_snapshot(
            version=version,
            tag=tag,
            seed=summary["seed"],
            config=config,
            cells=snapshot_cells,
            findings=findings,
            summary=summary,
        )
        snapshot_path = save_snapshot(snapshot, snapshot_dir)
        snapshot_info = {
            "version": version,
            "path": str(snapshot_path),
            "content_hash": snapshot["content_hash"],
        }

    report = {
        "schema": SCHEMA_REPORT,
        "tag": tag,
        "config": config,
        "paths": {k: str(v) for k, v in paths.items()},
        "summary": summary,
        "findings": findings,
        "findings_counts": count_findings(findings),
        "sites_registry": sites_payload.get("sites", []),
        "registry_findings": site_findings,
        "allocations": allocations,
        "hierarchy": hierarchy_result["hierarchy"],
        "arbitrations": hierarchy_result["arbitrations"],
        "arb_findings": hierarchy_result["arb_findings"],
        "sampling_ledger": sampling_ledger,
        "reconciliation": reconciliation,
        "legacy_comparison_summary": {
            "uniform_stride": legacy_stride,
            "failure_count": legacy_report["failure_count"],
            "burst_anchor_miss_count": legacy_report["burst_anchor_miss_count"],
            "top_failures": legacy_report["failures"][:15],
            "burst_anchor_misses": legacy_report["burst_anchor_misses"],
            "detail_file": "legacy_comparison.json",
        },
        "burst_recovery": burst_recovery,
        "diagnostics": diag_result["site_diagnostics"],
        "unreconstructable": unreconstructable,
        "cell_records": cell_records,
        "acceptance_passed": acceptance["passed"],
        "acceptance": acceptance,
        "snapshot": snapshot_info,
    }
    dump_json(out_dir / "sampling_report.json", report)
    return report


def verify_from_outputs(config_path: str | Path | None = None) -> dict[str, Any]:
    """从已落盘输出重新执行验收核对并刷新 acceptance_report.json。"""
    config = load_config(config_path)
    paths = _resolve_config_paths(config)
    out_dir = paths["out_dir"]
    manifest = load_json(paths["manifest"])
    events = load_jsonl(paths["events"])
    retained = load_jsonl(out_dir / "retained_events.jsonl")
    report = load_json(out_dir / "sampling_report.json")
    acceptance = run_acceptance(
        manifest=manifest,
        events=events,
        retained=retained,
        reconciliation=report["reconciliation"],
        unreconstructable=report.get("unreconstructable", []),
    )
    dump_json(out_dir / "acceptance_report.json", acceptance)
    return acceptance
