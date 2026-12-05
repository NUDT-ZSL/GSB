from __future__ import annotations

from pathlib import Path
from typing import Any

from .io_utils import read_json


def load_dataset(data_dir: str | Path) -> dict[str, Any]:
    """加载生成目录中的全部素材（配置、真值、舞谱、队形、节拍、帧、音频清单）。"""
    root = Path(data_dir)
    cfg = read_json(root / "config_used.json")
    ground_truth_path = root / "ground_truth.json"
    ground_truth = read_json(ground_truth_path) if ground_truth_path.exists() else None

    cameras: dict[str, dict[str, Any]] = {}
    for cam in cfg["cameras"]:
        cam_id = cam["id"]
        cameras[cam_id] = {
            "config": cam,
            "frames": read_json(root / "cameras" / cam_id / "frames.json"),
            "beats": read_json(root / "cameras" / cam_id / "beats.json"),
            "action_hits": read_json(root / "cameras" / cam_id / "action_hits.json"),
        }

    return {
        "data_dir": root,
        "cfg": cfg,
        "ground_truth": ground_truth,
        "formations": read_json(root / "score" / "formations.json"),
        "score": {
            "action_markers": read_json(root / "score" / "action_markers.json"),
            "beat_grid": read_json(root / "score" / "beat_grid.json"),
            "constraints": read_json(root / "score" / "constraints.json"),
        },
        "audio_manifest": read_json(root / "audio" / "audio_manifest.json"),
        "dataset_manifest": read_json(root / "dataset_manifest.json") if (root / "dataset_manifest.json").exists() else None,
        "cameras": cameras,
    }
