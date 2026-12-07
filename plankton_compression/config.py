from __future__ import annotations

import hashlib
import json
import os
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_ARTIFACT_ROOT = PROJECT_ROOT / "artifacts"

CLASS_NAMES = [
    "diatom_chain",
    "dinoflagellate",
    "copepod",
    "radiolarian",
    "foraminifera",
    "ciliate",
    "colonial_algae",
    "nauplius",
    "cyanobacteria",
    "spore",
]


@dataclass(frozen=True)
class DatasetConfig:
    seed: int = 20261208
    num_classes: int = 10
    train_per_class: int = 150
    val_per_class: int = 40
    image_size: int = 48
    generator_version: str = "plankton-microscopy-v1"

    def validate(self) -> None:
        if self.num_classes < 2 or self.num_classes > len(CLASS_NAMES):
            raise ValueError(
                f"num_classes must be between 2 and {len(CLASS_NAMES)}"
            )
        if self.train_per_class < 1 or self.val_per_class < 1:
            raise ValueError("per-class sample counts must be positive")
        if self.image_size < 16 or self.image_size % 4 != 0:
            raise ValueError("image_size must be >= 16 and divisible by 4")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, values: dict[str, Any]) -> "DatasetConfig":
        names = {field.name for field in cls.__dataclass_fields__.values()}  # type: ignore[attr-defined]
        return cls(**{key: value for key, value in values.items() if key in names})


@dataclass(frozen=True)
class ModelConfig:
    input_size: int = 48
    in_channels: int = 1
    channels: tuple[int, ...] = (12, 24, 48)
    hidden_dim: int = 96
    num_classes: int = 10

    def validate(self) -> None:
        if len(self.channels) != 3:
            raise ValueError("this architecture expects exactly three conv blocks")
        if self.input_size % 4 != 0:
            raise ValueError("input_size must be divisible by 4")
        if self.num_classes < 2:
            raise ValueError("num_classes must be >= 2")

    @property
    def flat_features(self) -> int:
        side = self.input_size // 4
        return self.channels[-1] * side * side

    def to_dict(self) -> dict[str, Any]:
        values = asdict(self)
        values["channels"] = list(self.channels)
        return values

    @classmethod
    def from_dict(cls, values: dict[str, Any]) -> "ModelConfig":
        values = dict(values)
        if "channels" in values:
            values["channels"] = tuple(int(item) for item in values["channels"])
        names = {field.name for field in cls.__dataclass_fields__.values()}  # type: ignore[attr-defined]
        return cls(**{key: value for key, value in values.items() if key in names})

    @classmethod
    def matching_dataset(cls, dataset: DatasetConfig) -> "ModelConfig":
        return cls(
            input_size=dataset.image_size,
            num_classes=dataset.num_classes,
        )


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write_json(path: str | Path, value: Any, *, indent: int = 2) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(target.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(value, handle, ensure_ascii=False, sort_keys=True, indent=indent)
        handle.write("\n")
    os.replace(tmp, target)


def read_json(path: str | Path) -> Any:
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def stage_config_id(pipeline_id: str, stage: str, model_id: str) -> str:
    return f"{pipeline_id}:{stage}:{model_id}"


def pipeline_id_for(dataset: DatasetConfig) -> str:
    return (
        f"plankton-compression-v1-s{dataset.seed}"
        f"-c{dataset.num_classes}-i{dataset.image_size}"
    )

