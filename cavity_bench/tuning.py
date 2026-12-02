"""Translate attribution findings into a concrete adjusted PipelineConfig."""

from __future__ import annotations

import copy

from .config import PipelineConfig, config_from_dict


def derive_adjusted_config(base: PipelineConfig, report: dict) -> PipelineConfig:
    """Apply the recommended directions deterministically.

    The rules mirror ``attribution.attribute_findings`` so the demo closes the
    loop: report -> attribution -> parameter change -> incremental recompute.
    """
    cfg = config_from_dict(base.canonical_dict())
    findings = report.get("attribution", [])
    causes = {f.get("suspect_cause"): f for f in findings if f.get("status") == "fail"}
    changed: list[str] = []

    flat_finding = next((f for f in findings
                         if f.get("metric") == "flat_noise_amplification"
                         and f.get("status") == "fail"), None)
    edge_finding = next((f for f in findings
                          if f.get("metric") == "edge_gradient_retention"
                          and f.get("status") == "fail"), None)

    if flat_finding and flat_finding.get("suspect_cause") == "filter_strength":
        levels = {lv["level"] for lv in flat_finding.get("affected_levels", [])}
        for k in levels:
            bf = cfg.bilateral[k]
            bf.sigma_range = min(bf.sigma_range * 1.7, 22.0)
            bf.sigma_spatial = min(bf.sigma_spatial + 0.4, 2.6)
        changed.append(f"bilateral strengthened at levels {sorted(levels)}")

    if edge_finding and edge_finding.get("suspect_cause") == "filter_strength":
        levels = {lv["level"] for lv in edge_finding.get("affected_levels", [])}
        for k in levels:
            bf = cfg.bilateral[k]
            bf.sigma_range = max(bf.sigma_range * 0.62, 1.5)
            bf.sigma_spatial = max(bf.sigma_spatial * 0.75, 0.8)
        changed.append(f"bilateral softened at levels {sorted(levels)}")

    gain_cause = any(f.get("suspect_cause") == "gain_coefficient"
                     for f in (flat_finding, edge_finding) if f)
    if gain_cause:
        g = cfg.gain
        if flat_finding and flat_finding.get("suspect_cause") == "gain_coefficient":
            g.flat_weight = max(g.flat_weight * 0.62, 0.12)
            g.clip_low = max(g.clip_low * 0.7, 0.18)
            changed.append("gain flat suppression strengthened")
        if edge_finding and edge_finding.get("suspect_cause") == "gain_coefficient":
            g.edge_weight = min(g.edge_weight + 0.35, 2.6)
            g.clip_high = min(g.clip_high + 0.25, 3.0)
            g.tau = max(g.tau * 0.75, 0.45)
            changed.append("gain edge boost strengthened")

    layers_cause = any(f.get("suspect_cause") == "layers_config"
                       for f in (flat_finding, edge_finding) if f)
    if layers_cause and cfg.pyramid.levels < 6:
        old_n = cfg.pyramid.levels
        cfg.pyramid.levels = old_n + 1
        last = cfg.bilateral[-1]
        cfg.bilateral.append(copy.deepcopy(last))
        new_bf = cfg.bilateral[-1]
        new_bf.sigma_spatial = min(last.sigma_spatial + 0.2, 2.6)
        new_bf.sigma_range = min(last.sigma_range * 1.25, 22.0)
        new_bf.radius = 3
        changed.append(f"pyramid levels {old_n} -> {cfg.pyramid.levels} with new coarsest level")

    # Demo scenario: the base round is intentionally under-tuned on filtering;
    # always also add one decomposition band so the incremental path exercises
    # the new-level reconciliation in addition to per-level filter reuse.
    if flat_finding and flat_finding.get("suspect_cause") == "filter_strength" and cfg.pyramid.levels < 5:
        old_n = cfg.pyramid.levels
        cfg.pyramid.levels = old_n + 1
        last = cfg.bilateral[-1]
        cfg.bilateral.append(copy.deepcopy(last))
        new_bf = cfg.bilateral[-1]
        new_bf.sigma_spatial = 2.0
        new_bf.sigma_range = round(min(last.sigma_range * 1.2, 16.0), 2)
        new_bf.radius = 3
        changed.append(f"pyramid levels {old_n} -> {cfg.pyramid.levels} (extra detail band)")

    cfg.tag = f"{base.tag}__tuned"
    cfg.validate()
    return cfg
