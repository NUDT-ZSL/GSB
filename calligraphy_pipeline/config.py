from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class Config:
    raw: dict[str, Any]
    path: Path
    root: Path

    def get(self, *keys: str, default: Any = None) -> Any:
        current: Any = self.raw
        for key in keys:
            if not isinstance(current, dict) or key not in current:
                return default
            current = current[key]
        return current

    @property
    def seed(self) -> int:
        return int(self.raw["seed"])

    @property
    def width(self) -> int:
        return int(self.raw["image"]["width"])

    @property
    def height(self) -> int:
        return int(self.raw["image"]["height"])

    def resolve(self, value: str | Path) -> Path:
        path = Path(value)
        return path if path.is_absolute() else (self.root / path).resolve()

    @property
    def data_dir(self) -> Path:
        return self.resolve(self.get("paths", "data_dir", default="data/samples"))

    @property
    def sample_name(self) -> str:
        return str(self.get("paths", "sample_name", default="fixed_sample"))

    @property
    def sample_dir(self) -> Path:
        return self.data_dir / self.sample_name

    @property
    def default_output_dir(self) -> Path:
        return self.resolve(self.get("paths", "output_dir", default="results/latest"))


def load_config(path: str | Path, root: str | Path | None = None) -> Config:
    config_path = Path(path).expanduser().resolve()
    raw = json.loads(config_path.read_text(encoding="utf-8"))
    if root is None:
        if config_path.parent.name == "config":
            config_root = config_path.parents[1]
        else:
            config_root = Path.cwd()
    else:
        config_root = Path(root).expanduser().resolve()
    return Config(raw=raw, path=config_path, root=config_root)
