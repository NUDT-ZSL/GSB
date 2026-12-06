"""Typed configuration for deterministic sample generation and retrieval."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any

from .errors import ConfigValidationError
from .paths import DEFAULT_DATA_ROOT, DEFAULT_OUTPUT_ROOT, REPO_ROOT


@dataclass(slots=True)
class Config:
    # Deterministic sample and algorithm seeds.
    master_seed: int = 20261207
    sample_seed: int = 20261207
    codebook_seed: int = 20261208

    # Generated collection / query shape.
    dimension: int = 48
    library_size: int = 1024
    query_count: int = 64
    group_count: int = 8
    local_anchors_per_group: int = 8
    group_center_scale: float = 3.2
    anchor_spread: float = 1.15
    noise_scale: float = 0.42
    query_noise_factor: float = 0.28

    # Product quantization.
    segments: int = 8
    codebook_size: int = 16
    kmeans_max_iterations: int = 60
    kmeans_tolerance: float = 1e-7

    # Inverted-bucket probe expansion.
    expansion_rule: str = "hamming_adc_bucket_scan"
    probe_segments: int = 2
    probe_codewords_per_segment: int = 3
    probe_bucket_limit: int = 32

    # Search and acceptance.
    top_k: int = 10
    recall_threshold: float = 0.90
    relative_error_threshold: float = 0.08
    attribution_quantile: float = 0.90
    max_inversion_examples: int = 20

    # Persistence.
    batch_id: str = "loan_batch_20261207"
    output_root: str = str(DEFAULT_OUTPUT_ROOT)
    data_root: str = str(DEFAULT_DATA_ROOT)
    sample_filename: str = "pq_appearance_sample.npz"

    def validate(self) -> "Config":
        if not Path(self.output_root).is_absolute():
            self.output_root = str((REPO_ROOT / self.output_root).resolve())
        if not Path(self.data_root).is_absolute():
            self.data_root = str((REPO_ROOT / self.data_root).resolve())

        def require_positive_int(name: str, value: Any) -> int:
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                raise ConfigValidationError(f"配置项 {name} 必须是正整数", {"value": value})
            return value

        require_positive_int("dimension", self.dimension)
        require_positive_int("library_size", self.library_size)
        require_positive_int("query_count", self.query_count)
        require_positive_int("group_count", self.group_count)
        require_positive_int("local_anchors_per_group", self.local_anchors_per_group)
        require_positive_int("segments", self.segments)
        require_positive_int("codebook_size", self.codebook_size)
        require_positive_int("kmeans_max_iterations", self.kmeans_max_iterations)
        require_positive_int("top_k", self.top_k)
        require_positive_int("probe_codewords_per_segment", self.probe_codewords_per_segment)
        if isinstance(self.probe_bucket_limit, bool) or not isinstance(self.probe_bucket_limit, int) or self.probe_bucket_limit < 0:
            raise ConfigValidationError("probe_bucket_limit 必须是非负整数（0 表示不限制）")

        if self.dimension % self.segments != 0:
            from .errors import DimensionSegmentError

            raise DimensionSegmentError(self.dimension, self.segments)
        if self.codebook_size > self.library_size:
            raise ConfigValidationError(
                "码本大小不能超过库内向量数量",
                {"codebook_size": self.codebook_size, "library_size": self.library_size},
            )
        if self.top_k > self.library_size:
            raise ConfigValidationError("top_k 不能超过库内向量数量")
        if not 0.0 <= self.recall_threshold <= 1.0:
            raise ConfigValidationError("recall_threshold 必须位于 [0, 1]")
        if self.relative_error_threshold < 0:
            raise ConfigValidationError("relative_error_threshold 不能为负")
        if not 0.0 < self.attribution_quantile <= 1.0:
            raise ConfigValidationError("attribution_quantile 必须位于 (0, 1]")
        if self.probe_segments < 0 or self.probe_segments > self.segments:
            raise ConfigValidationError(
                "probe_segments 必须位于 [0, segments]",
                {"probe_segments": self.probe_segments, "segments": self.segments},
            )
        if self.probe_codewords_per_segment > self.codebook_size:
            raise ConfigValidationError("probe_codewords_per_segment 不能超过码本大小")
        if self.expansion_rule not in {"hamming_top_codewords", "hamming_adc_bucket_scan"}:
            raise ConfigValidationError(
                "支持 hamming_top_codewords 或 hamming_adc_bucket_scan 跨桶扩展规则",
                {"expansion_rule": self.expansion_rule},
            )
        for name in ("master_seed", "sample_seed", "codebook_seed"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int):
                raise ConfigValidationError(f"配置项 {name} 必须是整数种子", {"value": value})
        for name in (
            "group_center_scale",
            "anchor_spread",
            "noise_scale",
            "query_noise_factor",
            "kmeans_tolerance",
        ):
            if not isinstance(getattr(self, name), (int, float)) or getattr(self, name) < 0:
                raise ConfigValidationError(f"配置项 {name} 必须是非负数值")
        if not self.batch_id or any(ch in self.batch_id for ch in ("/", "\\", "..", "\0")):
            raise ConfigValidationError("batch_id 必须是安全的目录名")
        return self

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Config":
        known = {item.name for item in fields(cls)}
        unknown = sorted(set(data) - known)
        if unknown:
            raise ConfigValidationError("配置包含未知字段", {"unknown_fields": unknown})
        config = cls(**data)
        return config.validate()

    @classmethod
    def from_json(cls, path: str | Path) -> "Config":
        with Path(path).open("r", encoding="utf-8") as handle:
            return cls.from_dict(json.load(handle))

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def to_json(self, path: str | Path) -> None:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(self.to_dict(), ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )

    @property
    def batch_dir(self) -> Path:
        return Path(self.output_root) / self.batch_id

    @property
    def sample_path(self) -> Path:
        return Path(self.data_root) / self.sample_filename

    @property
    def segment_width(self) -> int:
        return self.dimension // self.segments
