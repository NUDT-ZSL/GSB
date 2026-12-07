from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .metrics import ColorStats, color_stats_from_file
from .textutil import clamp, read_json, sha256_file


@dataclass(frozen=True)
class ReferencePlate:
    reference_id: str
    recipe_id: str
    glaze_name: str
    path: Path
    sha256: str
    stats: ColorStats
    default_for_recipe: bool = False

    @property
    def dominant_rgb_unit(self) -> tuple[float, float, float]:
        return tuple(channel / 255.0 for channel in self.stats.dominant_rgb)

    def to_record(self) -> dict[str, Any]:
        return {
            "reference_id": self.reference_id,
            "recipe_id": self.recipe_id,
            "glaze_name": self.glaze_name,
            "file_path": str(self.path),
            "sha256": self.sha256,
            "default_for_recipe": self.default_for_recipe,
            **self.stats.to_json(),
        }


class Gallery:
    def __init__(self, gallery_dir: str | Path, hue_bins: int) -> None:
        self.directory = Path(gallery_dir).resolve()
        self.index_path = self.directory / "index.json"
        if not self.index_path.exists():
            raise FileNotFoundError(
                f"缺少参考图库索引：{self.index_path}。请先运行 scripts/make_fixtures.py。"
            )
        index = read_json(self.index_path)
        entries = index.get("references")
        if not isinstance(entries, list) or not entries:
            raise ValueError(f"{self.index_path} 中 references 必须是非空列表")

        self.index = index
        self._by_key: dict[tuple[str, str], ReferencePlate] = {}
        self._by_id: dict[str, ReferencePlate] = {}
        self._defaults: dict[str, ReferencePlate] = {}
        for entry in entries:
            reference_id = str(entry["reference_id"])
            recipe_id = str(entry["recipe_id"])
            glaze_name = str(entry["glaze_name"])
            file_name = str(entry["file"])
            path = (self.directory / file_name).resolve()
            if not path.exists():
                raise FileNotFoundError(
                    f"参考釉片 {reference_id} 的文件不存在：{path}"
                )
            actual_sha = sha256_file(path)
            expected_sha = entry.get("sha256")
            if expected_sha and actual_sha != expected_sha:
                raise ValueError(
                    f"参考釉片 {reference_id} 的 SHA-256 与索引不一致，"
                    "请重新登记索引而不是静默替换基准图。"
                )
            plate = ReferencePlate(
                reference_id=reference_id,
                recipe_id=recipe_id,
                glaze_name=glaze_name,
                path=path,
                sha256=actual_sha,
                stats=color_stats_from_file(path, hue_bins),
                default_for_recipe=bool(entry.get("default_for_recipe", False)),
            )
            key = (recipe_id, glaze_name)
            if key in self._by_key:
                raise ValueError(f"图库索引存在重复键 recipe={recipe_id}, glaze={glaze_name}")
            if reference_id in self._by_id:
                raise ValueError(f"图库索引存在重复 reference_id：{reference_id}")
            self._by_key[key] = plate
            self._by_id[reference_id] = plate
            if plate.default_for_recipe:
                if recipe_id in self._defaults:
                    raise ValueError(f"配方 {recipe_id} 登记了多个默认釉片")
                self._defaults[recipe_id] = plate

    def find(self, recipe_id: str, glaze_name: str) -> ReferencePlate | None:
        return self._by_key.get((recipe_id, glaze_name))

    def default(self, recipe_id: str) -> ReferencePlate | None:
        return self._defaults.get(recipe_id)

    def by_id(self, reference_id: str) -> ReferencePlate | None:
        return self._by_id.get(reference_id)

    def all_plates(self) -> list[ReferencePlate]:
        return sorted(self._by_id.values(), key=lambda plate: plate.reference_id)


def estimate_oxides_from_reference(
    plate: ReferencePlate, oxide_bounds: dict[str, list[float]]
) -> dict[str, float]:
    red, green, blue = plate.stats.dominant_rgb
    saturation = plate.stats.mean_saturation
    value = plate.stats.mean_value
    estimates = {
        "SiO2": 0.46 + (value - 0.55) * 0.08,
        "Al2O3": 0.13 - (saturation - 0.35) * 0.025,
        "Fe2O3": 0.01 + max(0.0, red - (green + blue) / 2.0) / 255.0 * 0.18,
        "CaO": 0.20 + (value - 0.55) * 0.04,
        "MgO": 0.18 + max(0.0, blue - red / 2.0) / 255.0 * 0.12,
    }
    result: dict[str, float] = {}
    for oxide in oxide_bounds:
        low, high = oxide_bounds[oxide]
        result[oxide] = round(clamp(estimates.get(oxide, (low + high) / 2.0), low, high), 6)
    return result
