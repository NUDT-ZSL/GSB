"""Material id palette used by both raster colouring and report metadata."""

from __future__ import annotations

MATERIAL_PALETTE: dict[str, dict[str, object]] = {
    "unknown": {"id": 0, "label": "未说明材质", "rgb": [128, 128, 128]},
    "brick": {"id": 1, "label": "红砖", "rgb": [178, 82, 58]},
    "grey_brick": {"id": 2, "label": "灰砖", "rgb": [122, 126, 128]},
    "concrete": {"id": 3, "label": "混凝土", "rgb": [176, 172, 158]},
    "stone": {"id": 4, "label": "石材", "rgb": [151, 143, 124]},
    "wood": {"id": 5, "label": "木材", "rgb": [153, 111, 68]},
    "glass": {"id": 6, "label": "玻璃", "rgb": [91, 150, 170]},
    "metal": {"id": 7, "label": "金属", "rgb": [112, 119, 130]},
    "plaster": {"id": 8, "label": "涂料墙面", "rgb": [205, 197, 176]},
    "permeable_brick": {"id": 9, "label": "透水砖", "rgb": [166, 132, 96]},
    "asphalt": {"id": 10, "label": "沥青", "rgb": [77, 80, 84]},
    "paving": {"id": 11, "label": "地面铺装", "rgb": [170, 164, 148]},
    "soil": {"id": 12, "label": "土壤/草地", "rgb": [101, 133, 78]},
}


def palette_rgb(name: str) -> list[int]:
    info = MATERIAL_PALETTE.get(name, MATERIAL_PALETTE["unknown"])
    return list(info["rgb"])


def material_id(name: str) -> int:
    return int(MATERIAL_PALETTE.get(name, MATERIAL_PALETTE["unknown"])["id"])


def normalize_material(name: str | None) -> str:
    if not name or name not in MATERIAL_PALETTE:
        return "unknown"
    return name


def palette_report() -> dict[str, object]:
    return {
        "description": "材质编号与颜色一一对应；颜色图使用同一调色板。",
        "materials": {
            name: {
                "id": int(info["id"]),
                "label": str(info["label"]),
                "rgb": list(info["rgb"]),
            }
            for name, info in MATERIAL_PALETTE.items()
        },
    }


def color_palette_lut() -> "object":
    import numpy as np

    lut = np.zeros((max(int(info["id"]) for info in MATERIAL_PALETTE.values()) + 1, 3), dtype=np.uint8)
    for info in MATERIAL_PALETTE.values():
        lut[int(info["id"])] = np.asarray(info["rgb"], dtype=np.uint8)
    return lut
