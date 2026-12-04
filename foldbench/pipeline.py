"""High-level Workbench orchestration used by the GUI and the CLI/verify."""
from __future__ import annotations

import os
from typing import Any, Dict, List, Optional

import numpy as np
from PIL import Image

from .config import load_config, resolve_path, tolerances_from_config
from .diagnose import diagnose
from .edits import mutate_crease_angle, mutate_crease_coord, shift_art_region
from .generator import generate_sample, render_flat_image
from .folding import run_full_fold
from .incremental import IncrementalRecomputer
from .model import load_spec
from .storage import VersionStore
from .topology import build_registrations
from .views import render_contact_sheet


class Workbench:
    """Holds the current project state and drives recompute + persistence."""

    def __init__(self, cfg: Optional[Dict[str, Any]] = None,
                 store: Optional[VersionStore] = None,
                 project_id: Optional[str] = None):
        self.cfg = cfg or load_config()
        self.project_id = project_id or str(self.cfg.get("project_name", "aurora_carton"))
        db_path = self.cfg["storage"]["db_path"]
        self.store = store or VersionStore(db_path)
        self.versions_dir = resolve_path(self.cfg["storage"]["versions_dir"])
        os.makedirs(self.versions_dir, exist_ok=True)

        self.spec: Optional[Dict[str, Any]] = None
        self.image: Optional[Image.Image] = None
        self.source_dir: Optional[str] = None
        self.source_kind: str = "none"
        self.tolerances: Dict[str, float] = tolerances_from_config(self.cfg)

        self.fold: Optional[Dict[str, Dict[str, Any]]] = None
        self.registrations: List[Dict[str, Any]] = []
        self.defects: List[Dict[str, Any]] = []
        self.consistency: Optional[Dict[str, Any]] = None
        self.plan: Optional[Dict[str, Any]] = None
        self.current_version_id: Optional[int] = None
        self.history: Optional[Dict[str, Any]] = None

    # ------------------------------------------------------------- sources
    def generate_new(self, out_dir: Optional[str] = None,
                     label: str = "初始确定性样本") -> int:
        result = generate_sample(self.cfg, out_dir)
        self.spec = result["spec"]
        self.image = result["image"]
        self.source_dir = result["dir"]
        self.source_kind = "generated"
        self.tolerances = tolerances_from_config(self.cfg)
        self.fold = None
        self.history = None
        outcome = self.recompute_and_persist(label=label,
                                            edit_summary="按配置种子生成确定性展开稿")
        return outcome["version_id"]

    def load_project(self, dir_or_json: str, label: Optional[str] = None) -> int:
        path = os.path.abspath(dir_or_json)
        if os.path.isdir(path):
            spec_path = os.path.join(path, "dieline.json")
            png_path = os.path.join(path, "dieline.png")
        else:
            spec_path = path
            png_path = os.path.join(os.path.dirname(path), "dieline.png")
        spec = load_spec(spec_path)
        if os.path.isfile(png_path):
            image = Image.open(png_path).convert("RGB")
        else:
            image = render_flat_image(spec, self.cfg)
        if str(spec.get("generator", "")).startswith("foldbench-generator"):
            # Canonical re-render keeps vector edits and raster pixels in sync.
            image = render_flat_image(spec, self.cfg)
        self.spec = spec
        self.image = image
        self.source_dir = os.path.dirname(spec_path)
        self.source_kind = "loaded"
        self.tolerances = tolerances_from_config(self.cfg)
        self.fold = None
        self.history = None
        outcome = self.recompute_and_persist(
            label=label or f"加载展开稿 {os.path.basename(self.source_dir)}",
            edit_summary=f"加载 {spec_path}")
        return outcome["version_id"]

    # ----------------------------------------------------------- recompute
    def recompute_and_persist(self, label: str = "", edit_summary: str = "",
                              changed: Optional[List[Dict[str, Any]]] = None,
                              save: bool = True) -> Dict[str, Any]:
        assert self.spec is not None and self.image is not None
        regs = build_registrations(self.spec)
        self.registrations = regs

        if self.fold is None:
            full = run_full_fold(self.spec, self.cfg, self.image)
            self.fold = full["panels"]
            self.consistency = None
            self.plan = {"dirty_panels": list(self.fold.keys()),
                         "clean_panels": [], "direct_dirty": list(self.fold.keys())}
            recomputed = list(self.fold.keys())
        else:
            engine = IncrementalRecomputer(self.cfg, self.spec, self.image, cache=self.fold)
            result = engine.recompute(changed or [])
            self.fold = result["panels"]
            self.consistency = result["comparison"]
            self.plan = result["plan"]
            recomputed = result["recomputed_panels"]

        self.defects = diagnose({"panels": self.fold}, self.tolerances, self.spec)
        version_id = None
        if save:
            version_id = self.store.save_version(
                project_id=self.project_id, cfg=self.cfg, spec=self.spec,
                tolerances=self.tolerances, panels=self.fold, defects=self.defects,
                consistency=self.consistency, label=label, edit_summary=edit_summary)
            self.current_version_id = version_id
            self.export_version_files(version_id)
        return {"version_id": version_id, "defects": self.defects,
                "consistency": self.consistency, "plan": self.plan,
                "recomputed_panels": recomputed}

    def export_version_files(self, version_id: int) -> str:
        assert self.fold is not None and self.spec is not None
        vdir = os.path.join(self.versions_dir, f"v{version_id}")
        os.makedirs(vdir, exist_ok=True)
        for pid, panel in self.fold.items():
            if panel.get("preview_image") is not None:
                panel["preview_image"].save(os.path.join(vdir, f"panel_{pid}.png"), format="PNG")
        sheet, _ = render_contact_sheet(self.fold, self.spec, self.cfg, target_width=1600)
        sheet.save(os.path.join(vdir, "folded_contact.png"), format="PNG")
        return vdir

    # --------------------------------------------------------------- edits
    def edit_crease_coord(self, crease_id: str, new_coord: float,
                          label: Optional[str] = None) -> Dict[str, Any]:
        change = mutate_crease_coord(self.spec, crease_id, float(new_coord))
        return self._after_edit([change], label or f"折痕 {crease_id} 坐标改为 {new_coord}")

    def edit_crease_angle(self, crease_id: str, angle: float,
                          label: Optional[str] = None) -> Dict[str, Any]:
        change = mutate_crease_angle(self.spec, crease_id, float(angle))
        return self._after_edit([change], label or f"折痕 {crease_id} 折角改为 {angle}°")

    def edit_crease(self, crease_id: str, coord: Optional[float] = None,
                    angle: Optional[float] = None,
                    label: Optional[str] = None) -> Dict[str, Any]:
        """Apply crease coordinate and/or angle edits in one recompute/version."""
        changes = []
        summary_parts = []
        if coord is not None:
            changes.append(mutate_crease_coord(self.spec, crease_id, float(coord)))
            summary_parts.append(f"坐标→{coord}")
        if angle is not None:
            changes.append(mutate_crease_angle(self.spec, crease_id, float(angle)))
            summary_parts.append(f"折角→{angle}°")
        # Crease moves re-derive panel boundaries / tints, so the flat raster
        # must be re-rendered before the incremental fold consumes it.
        self.image = render_flat_image(self.spec, self.cfg)
        summary = label or f"折痕 {crease_id} 修改（{', '.join(summary_parts)}）"
        return self.recompute_and_persist(label=summary, edit_summary=summary, changed=changes)

    def edit_art_shift(self, region_id: str, dx: float, dy: float,
                       label: Optional[str] = None) -> Dict[str, Any]:
        change = shift_art_region(self.spec, region_id, float(dx), float(dy))
        self.image = render_flat_image(self.spec, self.cfg)
        return self._after_edit([change], label or f"图案 {region_id} 位移 ({dx},{dy})")

    def edit_tolerances(self, offset_px: Optional[float] = None,
                        stretch_ratio: Optional[float] = None,
                        mark_residual_px: Optional[float] = None) -> Dict[str, Any]:
        if offset_px is not None:
            self.tolerances["offset_px"] = float(offset_px)
        if stretch_ratio is not None:
            self.tolerances["stretch_ratio"] = float(stretch_ratio)
        if mark_residual_px is not None:
            self.tolerances["mark_residual_px"] = float(mark_residual_px)
        return self.recompute_and_persist(
            label="调整印前容差", edit_summary=f"tolerances={self.tolerances}",
            changed=[{"type": "tolerances"}])

    def _after_edit(self, changed: List[Dict[str, Any]], summary: str) -> Dict[str, Any]:
        return self.recompute_and_persist(label=summary, edit_summary=summary, changed=changed)

    # ------------------------------------------------------------- history
    def list_versions(self) -> List[Dict[str, Any]]:
        return self.store.list_versions(self.project_id)

    def load_history(self, version_id: int) -> Dict[str, Any]:
        self.history = self.store.load_version(version_id)
        return self.history

    def diff_versions(self, v_a: int, v_b: int) -> Dict[str, Any]:
        return self.store.diff_versions(v_a, v_b)

    def close(self) -> None:
        self.store.close()
