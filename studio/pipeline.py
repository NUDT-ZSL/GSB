"""End-to-end orchestration: load -> invert -> layer -> edge -> composite."""

from __future__ import annotations
from dataclasses import dataclass
from pathlib import Path

from .compositing import composite_all
from .diagnostics import render_alpha_panel, render_composite_panel
from .edge_analysis import analyze_edges
from .inversion import InversionResult, invert, layer_membership
from .model import SampleModel, load_sample
from .storage import write_version


@dataclass
class PipelineOutput:
    model: SampleModel
    result: InversionResult
    layers: dict
    edge: object
    composites: list
    manifest: dict


def run_sample(sample_dir: str | Path, store: str | Path) -> PipelineOutput:
    model = load_sample(sample_dir)
    result = invert(model)
    layers = layer_membership(result, model.mask)
    edge = analyze_edges(model, result)
    composites = composite_all(model, result)

    diag_dir = Path(store) / "_diagnostics" / model.label.sample_id / model.label.version
    diag_dir.mkdir(parents=True, exist_ok=True)
    alpha_panel = diag_dir / "alpha_transition.png"
    composite_panel = diag_dir / "composite_edge.png"
    render_alpha_panel(model, result, edge, alpha_panel)
    render_composite_panel(model, result, composites, edge, composite_panel)

    manifest = write_version(
        store,
        model,
        result,
        edge,
        layers,
        composites,
        {"diagnostics/alpha_transition.png": alpha_panel,
         "diagnostics/composite_edge.png": composite_panel},
    )
    return PipelineOutput(model, result, layers, edge, composites, manifest)
