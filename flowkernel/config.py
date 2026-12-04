"""生成参数、种子与路径配置。

配置文件 `config/generator_config.json` 是固定种子生成器的唯一参数来源，
记录随机种子、记录规模、月份跨度、省份偏斜权重、年龄段口径与各类产物路径。
所有相对路径均相对仓库根目录（本包的上一级）解析。
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = ROOT_DIR / "config" / "generator_config.json"
DEFAULT_DB_PATH = ROOT_DIR / "data" / "flow_kernel.db"
DEFAULT_RECORDS_PATH = ROOT_DIR / "data" / "records.jsonl"
DEFAULT_TEMPLATES_PATH = ROOT_DIR / "config" / "query_templates.json"


@dataclass(frozen=True)
class ProvinceSpec:
    """省份口径：code 为 GB/T 2260 前两位两位编码。"""

    code: str
    name: str
    short: str
    weight: int


@dataclass(frozen=True)
class AgeBandSpec:
    """年龄段口径，max_age=999 表示开放区间（如 60+）。"""

    key: str
    label: str
    min_age: int
    max_age: int
    weight: int


def default_provinces() -> list[ProvinceSpec]:
    return [
        ProvinceSpec("44", "广东省", "广东", 18),
        ProvinceSpec("33", "浙江省", "浙江", 14),
        ProvinceSpec("32", "江苏省", "江苏", 12),
        ProvinceSpec("31", "上海市", "上海", 10),
        ProvinceSpec("51", "四川省", "四川", 9),
        ProvinceSpec("42", "湖北省", "湖北", 8),
        ProvinceSpec("11", "北京市", "北京", 7),
        ProvinceSpec("43", "湖南省", "湖南", 6),
        ProvinceSpec("37", "山东省", "山东", 6),
        ProvinceSpec("53", "云南省", "云南", 4),
        ProvinceSpec("61", "陕西省", "陕西", 3),
        ProvinceSpec("45", "广西壮族自治区", "广西", 3),
    ]


def default_age_bands() -> list[AgeBandSpec]:
    return [
        AgeBandSpec("0-17", "0-17岁", 0, 17, 12),
        AgeBandSpec("18-29", "18-29岁", 18, 29, 34),
        AgeBandSpec("30-44", "30-44岁", 30, 44, 30),
        AgeBandSpec("45-59", "45-59岁", 45, 59, 17),
        AgeBandSpec("60+", "60岁及以上", 60, 999, 7),
    ]


@dataclass
class GeneratorConfig:
    seed: int = 20230707
    db_path: str = str(DEFAULT_DB_PATH)
    records_path: str = str(DEFAULT_RECORDS_PATH)
    templates_path: str = str(DEFAULT_TEMPLATES_PATH)
    config_path: str = str(DEFAULT_CONFIG_PATH)
    default_bare_month_year: int = 2023
    month_start: int = 202301
    month_end: int = 202308
    record_count: int = 6000
    template_count: int = 26
    guarantee_leaf_rows: int = 1
    provinces: list[ProvinceSpec] = field(default_factory=default_provinces)
    age_bands: list[AgeBandSpec] = field(default_factory=default_age_bands)

    def resolve(self, path: str | Path) -> Path:
        candidate = Path(path)
        return candidate if candidate.is_absolute() else ROOT_DIR / candidate

    @property
    def db_file(self) -> Path:
        return self.resolve(self.db_path)

    @property
    def records_file(self) -> Path:
        return self.resolve(self.records_path)

    @property
    def templates_file(self) -> Path:
        return self.resolve(self.templates_path)

    def month_values(self) -> list[int]:
        """返回跨度内全部整数年月（YYYYMM），含端点。"""
        start_year, start_month = divmod(self.month_start, 100)
        end_year, end_month = divmod(self.month_end, 100)
        result: list[int] = []
        year, month = start_year, start_month
        while (year, month) <= (end_year, end_month):
            result.append(year * 100 + month)
            month += 1
            if month == 13:
                month = 1
                year += 1
        return result

    def to_json(self) -> dict[str, Any]:
        data = asdict(self)
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "GeneratorConfig":
        known = {f.name for f in cls.__dataclass_fields__.values()}  # type: ignore[attr-defined]
        kwargs: dict[str, Any] = {}
        for key in known:
            if key not in data:
                continue
            value = data[key]
            if key == "provinces":
                kwargs[key] = [ProvinceSpec(**item) for item in value]
            elif key == "age_bands":
                kwargs[key] = [AgeBandSpec(**item) for item in value]
            else:
                kwargs[key] = value
        return cls(**kwargs)

    def save(self, path: str | Path | None = None) -> Path:
        target = Path(path) if path else self.resolve(self.config_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps(self.to_json(), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        return target


def load_config(path: str | Path | None = None, *, create_if_missing: bool = True) -> GeneratorConfig:
    """读取配置；文件缺失时返回内置默认配置并可落盘。"""
    target = Path(path) if path else DEFAULT_CONFIG_PATH
    if not target.is_absolute():
        target = ROOT_DIR / target
    if target.exists():
        data = json.loads(target.read_text(encoding="utf-8"))
        cfg = GeneratorConfig.from_dict(data)
        cfg.config_path = str(target)
        return cfg
    cfg = GeneratorConfig(config_path=str(target))
    if create_if_missing:
        cfg.save(target)
    return cfg
