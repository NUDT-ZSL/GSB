"""样本配置加载与求解参数。

配置为 JSON 文件，路径类字段（data_dir/db_path/report_dir）相对于
进程当前工作目录解析；CLI 可通过命令行参数覆盖。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .codes import ConfigError

DEFAULT_CONFIG_PATH = "configs/sample_config.json"


@dataclass
class SolverConfig:
    feature_dim: int = 24
    click_multiplier: float = 2.0  # 点击事件在归一停留权重上的额外倍数
    top_topics_k: int = 2  # 取会话兴趣最高的若干主题
    recall_top_n: int = 12  # 进入约束重排的候选数量
    evidence_limit: int = 8  # 每个推荐项默认展示的证据条数
    eye_level_cm: float = 150.0  # 设计师视线高度基准
    eye_band_cm: float = 60.0  # 层高偏离视线高度的线性衰减带宽
    eye_weight: float = 0.6  # 规则可行度中视线高度权重
    slack_weight: float = 0.4  # 规则可行度中容量余量权重
    interest_weight: float = 0.65  # 最终排序中兴趣得分权重
    feasibility_weight: float = 0.35  # 最终排序中规则可行度权重
    score_eps: float = 1e-9
    # 品类冲突对（任一侧命中候选品类与邻接品类即判冲突）；
    # 也支持主题标识，加载后按 品类->主题 映射展开。
    conflict_pairs: list[list[str]] = field(default_factory=list)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "SolverConfig":
        known = {f.name for f in cls.__dataclass_fields__.values()}
        unknown = set(raw) - known
        if unknown:
            raise ConfigError(f"solver 配置包含未知字段: {sorted(unknown)}")
        cfg = cls(**raw)
        if cfg.top_topics_k < 1 or cfg.recall_top_n < 1:
            raise ConfigError("top_topics_k 与 recall_top_n 必须 >= 1")
        if cfg.interest_weight + cfg.feasibility_weight <= 0:
            raise ConfigError("排序权重之和必须为正")
        return cfg


@dataclass
class AppConfig:
    config_path: Path
    seed: int
    store_id: str
    batch_id: str
    data_dir: Path
    db_path: Path
    report_dir: Path
    generator: dict[str, Any]
    solver: SolverConfig
    raw: dict[str, Any]

    @property
    def config_hash(self) -> str:
        import hashlib

        blob = json.dumps(self.raw, ensure_ascii=False, sort_keys=True).encode("utf-8")
        return hashlib.sha256(blob).hexdigest()[:16]

    def resolve(self, maybe_path: str | Path) -> Path:
        path = Path(maybe_path)
        return path if path.is_absolute() else Path.cwd() / path


def load_config(
    config_path: str | Path = DEFAULT_CONFIG_PATH,
    *,
    store_id: str | None = None,
    batch_id: str | None = None,
    data_dir: str | Path | None = None,
    db_path: str | Path | None = None,
    report_dir: str | Path | None = None,
) -> AppConfig:
    path = Path(config_path)
    if not path.exists():
        raise ConfigError(f"配置文件不存在: {path}")
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ConfigError(f"配置文件 JSON 解析失败 {path}: {exc}") from exc

    try:
        seed = int(raw["seed"])
        cfg_store = str(raw["store_id"])
        cfg_batch = str(raw["batch_id"])
        paths = raw.get("paths", {})
        solver_raw = raw.get("solver", {})
        generator_raw = raw.get("generator", {})
    except KeyError as exc:
        raise ConfigError(f"配置缺少必需字段: {exc}") from exc

    app = AppConfig(
        config_path=path.resolve(),
        seed=seed,
        store_id=store_id or cfg_store,
        batch_id=batch_id or cfg_batch,
        data_dir=Path(data_dir) if data_dir else Path(paths.get("data_dir", "data/sample")),
        db_path=Path(db_path) if db_path else Path(paths.get("db_path", "output/store_interest.db")),
        report_dir=Path(report_dir)
        if report_dir
        else Path(paths.get("report_dir", "output/reports")),
        generator=generator_raw,
        solver=SolverConfig.from_dict(solver_raw),
        raw=raw,
    )
    # 相对路径统一锚定到当前工作目录（CLI 通常在仓库根目录运行）。
    if not app.data_dir.is_absolute():
        app.data_dir = Path.cwd() / app.data_dir
    if not app.db_path.is_absolute():
        app.db_path = Path.cwd() / app.db_path
    if not app.report_dir.is_absolute():
        app.report_dir = Path.cwd() / app.report_dir
    return app
