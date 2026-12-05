from __future__ import annotations

from pathlib import Path

from .generate import generate_dataset


def ensure_dataset(data_dir: str | Path, config_path: str | Path | None = None) -> Path:
    """素材目录缺失关键产物时按固定种子自动生成，保证服务/命令开箱可跑。"""
    root = Path(data_dir)
    if not (root / "config_used.json").exists() or not (root / "ground_truth.json").exists():
        generate_dataset(config_path, root)
    return root
