"""全量重建流水线：装载 -> 规范化 -> 估计 -> 链路 -> 缺口 -> 裁决 -> 总量修正。"""
from __future__ import annotations

from typing import Any

from . import config as C
from .gaps import build_gap_diagnostics
from .inputs import Dataset
from .linkstate import build_link_result
from .normalize import build_normalized_events
from .reconstruct import reconstruct_all
from .tasks import adjudicate, attach_link_summary, build_drivers


def build_total_estimates(recon: dict[str, dict[str, Any]],
                          gap_result: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """把缺口不可恢复部分的扩张估计并入逐层级总量，给出端到端总量区间。"""
    totals: dict[str, dict[str, Any]] = {}
    for task_id, rec in recon.items():
        corr = gap_result["corrections"].get(task_id,
                                            {"unrec_true_point": 0.0,
                                             "unrec_true_low": 0.0,
                                             "unrec_true_high": 0.0})
        total_point = rec["estimate"] + corr["unrec_true_point"]
        total_low = rec["ci_low"] + corr["unrec_true_low"]
        total_high = rec["ci_high"] + corr["unrec_true_high"]
        totals[task_id] = {
            "total_estimate": round(total_point, 3),
            "total_ci_low": round(max(0.0, total_low), 3),
            "total_ci_high": round(total_high, 3),
            "gap_correction_point": round(corr["unrec_true_point"], 3),
            "gap_correction_low": round(corr["unrec_true_low"], 3),
            "gap_correction_high": round(corr["unrec_true_high"], 3),
        }
    return totals


def run_full(ds: Dataset) -> dict[str, Any]:
    norm = build_normalized_events(ds)
    recon = reconstruct_all(ds, norm)
    link = build_link_result(ds, norm)
    attach_link_summary(ds, link)
    z = float(ds.seed_config.get("ci_z", C.Z99)) or C.Z99
    gaps = build_gap_diagnostics(ds, norm, link, recon, z=z)
    drivers = build_drivers(ds, recon, gaps, link)
    adj = adjudicate(ds, drivers)
    totals = build_total_estimates(recon, gaps)
    return {
        "digest": ds.config_digest,
        "norm_events": norm,
        "recon": recon,
        "link": link,
        "gaps": gaps,
        "drivers": drivers,
        "decisions": adj["decisions"],
        "capacity_ledger": adj["capacity_ledger"],
        "decision_counts": adj["decision_counts"],
        "totals": totals,
        "load_errors": ds.load_errors,
    }
