"""带版本标识的快照目录、旧快照版本闸门与轮次比较。

每个融合轮次写入独立目录 ``snapshots/run_<UTC时间>_<参数版本短哈希>/``，
内含 ``manifest.json``（schema 版本、参数版本、种子、配置、产物清单与
校验和）。加载旧快照参与当前重构时必须通过版本闸门：

- ``schema_version`` 不被支持 -> ``SnapshotVersionError``；
- ``param_version`` 与当前 ``FusionConfig.param_version`` 不一致 ->
  ``StaleSnapshotError``，拒绝把过期层级结果用于当前重构。

上一轮快照始终保留，仅读取其指标/底图做同设施区域变化比较，不参与重构。
"""
from __future__ import annotations

import hashlib
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import numpy as np

from . import SCHEMA_VERSION
from .config import FusionConfig


class SnapshotVersionError(RuntimeError):
    """快照结构版本不受支持。"""


class StaleSnapshotError(SnapshotVersionError):
    """快照参数版本与当前配置不一致，其层级结果禁止参与当前重构。"""


def utc_stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


class SnapshotStore:
    def __init__(self, root: str | Path = "snapshots") -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.index_path = self.root / "index.json"

    # ------------------------------------------------------------------
    def create_run_dir(self, config: FusionConfig) -> Path:
        run_id = f"run_{utc_stamp()}_{config.param_version[3:11]}"
        path = self.root / run_id
        suffix = 1
        while path.exists():
            path = self.root / f"{run_id}_{suffix:02d}"
            suffix += 1
        path.mkdir(parents=True)
        (path / "pyramid_source").mkdir()
        (path / "pyramid_fused").mkdir()
        (path / "weights").mkdir()
        (path / "reports").mkdir()
        (path / "outputs").mkdir()
        (path / "inputs").mkdir()
        return path

    def write_manifest(
        self,
        run_dir: Path,
        config: FusionConfig,
        *,
        status: str = "complete",
        acceptance_passed: bool | None = None,
        extra: Dict[str, Any] | None = None,
    ) -> Dict[str, Any]:
        files: Dict[str, Dict[str, Any]] = {}
        for path in sorted(run_dir.rglob("*")):
            if path.is_file() and path.name != "manifest.json":
                rel = path.relative_to(run_dir).as_posix()
                files[rel] = {"bytes": path.stat().st_size, "sha256": sha256_file(path)}
        manifest = {
            "run_id": run_dir.name,
            "created_at_utc": datetime.now(timezone.utc).isoformat(),
            "schema_version": SCHEMA_VERSION,
            "param_version": config.param_version,
            "seed": int(config.seed),
            "size": int(config.size),
            "pyramid_levels": int(config.pyramid_levels),
            "status": status,
            "acceptance_passed": acceptance_passed,
            "config": _config_dict(config),
            "files": files,
        }
        if extra:
            manifest.update(extra)
        with open(run_dir / "manifest.json", "w", encoding="utf-8") as handle:
            json.dump(manifest, handle, ensure_ascii=False, indent=2)
        self._update_index(run_dir, manifest)
        return manifest

    def _update_index(self, run_dir: Path, manifest: Dict[str, Any]) -> None:
        index: List[Dict[str, Any]] = []
        if self.index_path.exists():
            try:
                index = json.loads(self.index_path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                index = []
        index = [item for item in index if item.get("run_dir") != run_dir.name]
        index.append({
            "run_dir": run_dir.name,
            "path": str(run_dir),
            "created_at_utc": manifest["created_at_utc"],
            "schema_version": manifest["schema_version"],
            "param_version": manifest["param_version"],
            "seed": manifest["seed"],
            "status": manifest["status"],
            "acceptance_passed": manifest.get("acceptance_passed"),
        })
        index.sort(key=lambda item: item["created_at_utc"])
        self.index_path.write_text(json.dumps(index, ensure_ascii=False, indent=2), encoding="utf-8")

    def list_runs(self) -> List[Path]:
        return sorted([p for p in self.root.glob("run_*") if p.is_dir() and (p / "manifest.json").exists()])

    def latest(self) -> Optional[Path]:
        runs = self.list_runs()
        return runs[-1] if runs else None

    def previous_run(self, current: Path) -> Optional[Path]:
        runs = self.list_runs()
        current_name = current.name
        earlier = [p for p in runs if p.name != current_name and p.name < current_name]
        return earlier[-1] if earlier else (runs[-2] if len(runs) >= 2 else None)

    # ------------------------------------------------------------------
    def load_manifest(self, run_dir: str | Path) -> Dict[str, Any]:
        run_dir = Path(run_dir)
        manifest_path = run_dir / "manifest.json"
        if not manifest_path.exists():
            raise FileNotFoundError(f"快照缺少 manifest.json: {manifest_path}")
        return json.loads(manifest_path.read_text(encoding="utf-8"))

    def gate_for_reconstruction(
        self, run_dir: str | Path, config: FusionConfig
    ) -> Dict[str, Any]:
        """版本闸门：不匹配即抛异常，调用方不得加载其层级参与重构。"""
        manifest = self.load_manifest(run_dir)
        schema = manifest.get("schema_version")
        if schema != SCHEMA_VERSION:
            raise SnapshotVersionError(
                f"快照 {run_dir} 的 schema_version={schema!r} 不受支持，"
                f"当前为 {SCHEMA_VERSION}，拒绝加载层级结果。"
            )
        stale_version = manifest.get("param_version")
        current_version = config.param_version
        if stale_version != current_version:
            raise StaleSnapshotError(
                f"快照 {run_dir} 参数版本为 {stale_version}，当前融合参数版本为 "
                f"{current_version}；参数已变化，拒绝把过期细节层/近似层参与当前重构。"
                f"如需跨轮比较请使用 compare 读取指标而非层级。"
            )
        return manifest

    def load_fused_pyramid(self, run_dir: str | Path, config: FusionConfig) -> Dict[str, Any]:
        """通过闸门后加载快照中的融合金字塔与底图（用于重构核验）。"""
        run_dir = Path(run_dir)
        self.gate_for_reconstruction(run_dir, config)
        levels = config.pyramid_levels
        fused_details = [
            np.load(run_dir / "pyramid_fused" / f"fused_rgb_detail_l{level}.npy")
            for level in range(levels)
        ]
        fused_top = np.load(run_dir / "pyramid_fused" / "fused_rgb_approx_top.npy")
        fused_base = np.load(run_dir / "outputs" / "fused_base.npy")
        return {
            "fused_details": fused_details,
            "fused_top": fused_top,
            "fused_base": fused_base,
        }

    def load_metrics(self, run_dir: str | Path) -> Optional[Dict[str, Any]]:
        path = Path(run_dir) / "reports" / "metrics.json"
        if not path.exists():
            return None
        return json.loads(path.read_text(encoding="utf-8"))


def _config_dict(config: FusionConfig) -> Dict[str, Any]:
    import dataclasses
    return dataclasses.asdict(config)


def compare_runs(
    store: SnapshotStore,
    previous: Path,
    current: Path,
    current_param_version: Optional[str] = None,
) -> Dict[str, Any]:
    """比较两轮快照的同设施融合变化（只读指标与底图，不做重构）。"""
    current_manifest = None
    if (current / "manifest.json").exists():
        current_manifest = store.load_manifest(current)
    comparison: Dict[str, Any] = {
        "previous_run": previous.name,
        "current_run": current.name,
        "previous_param_version": store.load_manifest(previous).get("param_version"),
        "current_param_version": current_param_version
        or (current_manifest.get("param_version") if current_manifest else None),
        "same_param_version": store.load_manifest(previous).get("param_version")
        == (current_param_version or (current_manifest.get("param_version") if current_manifest else None)),
    }
    prev_base_path = previous / "outputs" / "fused_base.npy"
    curr_base_path = current / "outputs" / "fused_base.npy"
    if prev_base_path.exists() and curr_base_path.exists():
        prev_base = np.load(prev_base_path)
        curr_base = np.load(curr_base_path)
        if prev_base.shape == curr_base.shape:
            diff = np.abs(curr_base - prev_base)
            comparison["fused_base_diff"] = {
                "mean_abs_diff": float(diff.mean()),
                "max_abs_diff": float(diff.max()),
                "changed_pixel_ratio_gt_0.02": float(np.mean(diff.max(axis=-1) > 0.02))
                if diff.ndim == 3 else float(np.mean(diff > 0.02)),
            }
    prev_metrics = store.load_metrics(previous)
    curr_metrics = store.load_metrics(current)
    if prev_metrics and curr_metrics:
        comparison["metric_deltas"] = _metric_deltas(prev_metrics, curr_metrics)
    return comparison


def _metric_deltas(prev: Dict[str, Any], curr: Dict[str, Any]) -> Dict[str, Any]:
    deltas: Dict[str, Any] = {}
    for key in ("edge_smooth", "anomaly"):
        if key in prev and key in curr:
            p, c = prev[key], curr[key]
            if isinstance(p, dict) and isinstance(c, dict):
                for metric in ("mean_abs_offset_px", "p95_abs_offset_px", "max_abs_offset_px",
                               "mean_retention"):
                    if metric in p and metric in c:
                        deltas[f"{key}.{metric}"] = round(float(c[metric]) - float(p[metric]), 5)
    prev_regions = {r["region_id"]: r for r in prev.get("anomaly", {}).get("regions", [])}
    curr_regions = {r["region_id"]: r for r in curr.get("anomaly", {}).get("regions", [])}
    region_delta = {}
    for rid, row in curr_regions.items():
        if rid in prev_regions:
            region_delta[rid] = round(
                float(row["retention_rate"]) - float(prev_regions[rid]["retention_rate"]), 5
            )
    if region_delta:
        deltas["anomaly_retention_by_region_delta"] = region_delta
    return deltas


def remove_snapshot(path: str | Path) -> None:
    path = Path(path)
    if path.exists():
        shutil.rmtree(path)
