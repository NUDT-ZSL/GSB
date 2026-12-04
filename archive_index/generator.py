"""固定种子的档案目录生成器（业务要求 6）。

同一份 ``GeneratorConfig`` 与同一个种子重复生成，得到**逐字节相同**的目录
文件（不写入时间戳等不确定性内容），使跳跃命中与字节核算可在已知答案上
复算。所有随机选择都来自独立的 ``random.Random(seed)`` 实例，调用顺序固定。

可配置项：种子、记录数、主题词表与分布权重、每记录主题词个数范围、
开放年份跨度与赋值模式（uniform 随机 / ordered 按档案号单调分段）、
密级比例、档案号起始值与零填充宽度。
"""

from __future__ import annotations

import hashlib
import json
import random
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from .model import SECURITY_LABELS_ZH, SECURITY_ORDER

DEFAULT_TERMS: tuple[str, ...] = (
    "经济",
    "合同",
    "人事",
    "财务",
    "基建",
    "司法",
    "民生",
    "教育",
    "医疗",
    "交通",
    "能源",
    "档案",
)

DEFAULT_SECURITY_WEIGHTS: dict[str, float] = {
    "public": 0.55,
    "internal": 0.25,
    "secret": 0.12,
    "confidential": 0.06,
    "top_secret": 0.02,
}


@dataclass
class GeneratorConfig:
    seed: int = 20261204
    record_count: int = 12000
    id_start: int = 1
    id_width: int = 0
    terms: list[str] = field(default_factory=lambda: list(DEFAULT_TERMS))
    term_weights: list[float] | None = None
    min_terms: int = 1
    max_terms: int = 4
    year_min: int = 1985
    year_max: int = 2024
    #: uniform：年份独立均匀随机；ordered：年份随档案号单调分段（便于演示年份窗口跳跃）。
    year_mode: str = "uniform"
    security_weights: dict[str, float] = field(
        default_factory=lambda: dict(DEFAULT_SECURITY_WEIGHTS)
    )
    include_header: bool = True

    def validate(self) -> None:
        if self.record_count <= 0:
            raise ValueError("record_count 必须为正整数")
        if self.id_start <= 0:
            raise ValueError("id_start 必须为正整数")
        if self.id_width < 0:
            raise ValueError("id_width 不能为负")
        if not self.terms:
            raise ValueError("terms 不能为空")
        if self.term_weights is not None and len(self.term_weights) != len(self.terms):
            raise ValueError("term_weights 长度必须与 terms 一致")
        if self.min_terms <= 0 or self.max_terms < self.min_terms:
            raise ValueError("主题词个数范围非法")
        if self.year_min > self.year_max:
            raise ValueError("年份跨度非法: year_min > year_max")
        if self.year_mode not in ("uniform", "ordered"):
            raise ValueError(f"未知 year_mode: {self.year_mode}")
        unknown_levels = set(self.security_weights) - set(SECURITY_ORDER)
        if unknown_levels:
            raise ValueError(f"密级比例包含未知等级: {sorted(unknown_levels)}")
        if any(weight < 0 for weight in self.security_weights.values()):
            raise ValueError("密级权重不能为负")
        if sum(self.security_weights.values()) <= 0:
            raise ValueError("密级权重之和必须为正")
        if self.term_weights is not None and any(weight < 0 for weight in self.term_weights):
            raise ValueError("主题词权重不能为负")

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False, sort_keys=True, separators=(",", ":"))

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "GeneratorConfig":
        known = {field.name for field in cls.__dataclass_fields__.values()}  # type: ignore[attr-defined]
        return cls(**{key: value for key, value in data.items() if key in known})


@dataclass
class GenerationResult:
    path: str
    seed: int
    record_count: int
    byte_size: int
    sha256: str
    config_json: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "seed": self.seed,
            "record_count": self.record_count,
            "byte_size": self.byte_size,
            "sha256": self.sha256,
            "config": json.loads(self.config_json),
        }


def _year_for_index(index: int, config: GeneratorConfig, rng: random.Random) -> int:
    if config.year_mode == "uniform":
        return rng.randint(config.year_min, config.year_max)
    span = config.year_max - config.year_min + 1
    # 单调分段：第 index 条记录落在其序号对应的年份段，边界确定可复算。
    return config.year_min + min(span - 1, (index * span) // max(1, config.record_count))


def generate_catalog_text(config: GeneratorConfig) -> str:
    """按配置生成目录文本（纯函数：同配置同种子输出逐字节一致）。"""
    config.validate()
    rng = random.Random(config.seed)
    lines: list[str] = []
    if config.include_header:
        lines.append("# archive-catalog/1")
        lines.append(f"# seed: {config.seed}")
        lines.append(f"# config: {config.to_json()}")
        lines.append("# fields: archive_id|terms|open_year|security")

    level_keys = list(config.security_weights.keys())
    level_weights = [config.security_weights[key] for key in level_keys]
    term_weights = config.term_weights

    for index in range(config.record_count):
        archive_id = config.id_start + index
        id_token = f"{archive_id:0{config.id_width}d}" if config.id_width else str(archive_id)

        term_count = rng.randint(config.min_terms, config.max_terms)
        chosen = rng.choices(config.terms, weights=term_weights, k=term_count)
        terms = sorted(dict.fromkeys(chosen))

        open_year = _year_for_index(index, config, rng)
        security = rng.choices(level_keys, weights=level_weights, k=1)[0]
        label = SECURITY_LABELS_ZH[security]

        lines.append(f"{id_token}|{','.join(terms)}|{open_year}|{label}")

    return "\n".join(lines) + "\n"


def generate_catalog(
    out_path: str | Path,
    config: GeneratorConfig | None = None,
    **overrides: Any,
) -> GenerationResult:
    """生成目录文件并返回字节 / 哈希核算结果。"""
    config = config or GeneratorConfig()
    if overrides:
        config = GeneratorConfig.from_dict({**asdict(config), **overrides})
    text = generate_catalog_text(config)
    data = text.encode("utf-8")
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(data)
    return GenerationResult(
        path=str(out),
        seed=config.seed,
        record_count=config.record_count,
        byte_size=len(data),
        sha256=hashlib.sha256(data).hexdigest(),
        config_json=config.to_json(),
    )
