from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any

from .errors import BusinessError


DEFAULT_DEFECT_MAPPING: dict[str, dict[str, str]] = {
    "temperature_ramp": {
        "code": "EDGE_BUBBLE",
        "name": "边部气泡",
    },
    "surface_texture_fluctuation": {
        "code": "RIPPLE",
        "name": "波纹",
    },
    "pressure_drop": {
        "code": "STONE",
        "name": "结石",
    },
}

DEFAULT_EVENT_RULES: dict[str, dict[str, float | int]] = {
    "temperature_ramp": {
        "rate_min": 7.5,
        "rate_max": 12.5,
        "duration_min": 14,
        "duration_max": 20,
    },
    "surface_texture_fluctuation": {
        "frequency_min": 0.28,
        "frequency_max": 0.55,
        "amplitude_scale_min": 0.85,
        "amplitude_scale_max": 1.15,
        "duration_min": 16,
        "duration_max": 24,
    },
    "pressure_drop": {
        "magnitude_min": 16.0,
        "magnitude_max": 28.0,
        "drop_minutes_min": 2,
        "drop_minutes_max": 4,
        "duration_min": 10,
        "duration_max": 16,
    },
}


@dataclass
class Config:
    seed: int = 20261204
    n_kilns: int = 8
    minutes_per_kiln: int = 238
    sample_interval_minutes: int = 1
    window_minutes: int = 30
    stride_minutes: int = 15
    tail_policy: str = "drop"
    events_per_kiln: int = 3
    event_min_overlap_minutes: int = 5
    texture_dim: int = 4
    validation_anomaly_per_event: int = 1

    defect_mapping: dict[str, dict[str, str]] = None  # type: ignore[assignment]
    event_rules: dict[str, dict[str, float | int]] = None  # type: ignore[assignment]

    epochs: int = 60
    learning_rate: float = 0.025
    optimizer: str = "adam"
    adam_beta1: float = 0.9
    adam_beta2: float = 0.999
    adam_epsilon: float = 1e-8
    grad_clip_norm: float = 5.0

    temperature: float = 0.18
    negative_loss_weight: float = 1.0

    branch_conv_channels: list[int] = None  # type: ignore[assignment]
    conv_kernel: int = 5
    branch_dim: int = 32
    fusion_dim: int = 64
    projection_hidden: int = 32
    embedding_dim: int = 16

    hard_per_anchor: int = 2
    base_negative_weight: float = 1.0
    hard_weight_same_kiln_diff: float = 2.5
    hard_weight_cross_kiln_diff: float = 1.5
    pseudo_negative_weight: float = 0.25
    pseudo_suppressed_weight: float = 0.0
    pseudo_suppression_threshold: float = 0.72

    support_top_k: int = 10
    vote_power: float = 4.0
    prototype_temperature: float = 0.1
    hit_at_k: list[int] = None  # type: ignore[assignment]
    weak_hit_threshold: float = 0.85

    output_dir: str = "results/run_default"
    run_name: str = "run"

    def __post_init__(self) -> None:
        if self.defect_mapping is None:
            self.defect_mapping = json.loads(json.dumps(DEFAULT_DEFECT_MAPPING))
        if self.event_rules is None:
            self.event_rules = json.loads(json.dumps(DEFAULT_EVENT_RULES))
        if self.branch_conv_channels is None:
            self.branch_conv_channels = [16, 32]
        if self.hit_at_k is None:
            self.hit_at_k = [1, 3, 5]


def _config_error(message: str) -> BusinessError:
    return BusinessError("E_CONFIG_INVALID", message, exit_code=2)


def validate_config(cfg: Config) -> None:
    if not isinstance(cfg.seed, int) or cfg.seed < 0:
        raise _config_error("seed 必须是非负整数")
    if not isinstance(cfg.n_kilns, int) or cfg.n_kilns < 3:
        raise _config_error("n_kilns 必须是至少 3 的整数")
    if not isinstance(cfg.minutes_per_kiln, int) or cfg.minutes_per_kiln < 60:
        raise _config_error("minutes_per_kiln 必须是至少 60 的整数")
    if cfg.sample_interval_minutes != 1:
        raise _config_error("当前生成器按分钟采样，sample_interval_minutes 必须为 1")
    if not isinstance(cfg.window_minutes, int) or cfg.window_minutes < 8:
        raise _config_error("window_minutes 必须是至少 8 的整数")
    if not isinstance(cfg.stride_minutes, int) or cfg.stride_minutes < 1:
        raise _config_error("stride_minutes 必须是正整数")
    if cfg.stride_minutes > cfg.window_minutes:
        raise _config_error("stride_minutes 不能大于 window_minutes")
    if cfg.window_minutes >= cfg.minutes_per_kiln:
        raise _config_error("window_minutes 必须小于 minutes_per_kiln")
    if cfg.tail_policy not in {"drop", "zero_pad"}:
        raise _config_error("tail_policy 只能是 drop 或 zero_pad")
    if not isinstance(cfg.events_per_kiln, int) or cfg.events_per_kiln < 1:
        raise _config_error("events_per_kiln 必须是正整数")
    if cfg.events_per_kiln != len(DEFAULT_DEFECT_MAPPING):
        raise _config_error("当前规则生成器要求每个窑期依次覆盖三类异常，events_per_kiln 必须为 3")
    if cfg.event_min_overlap_minutes < 1 or cfg.event_min_overlap_minutes > cfg.window_minutes:
        raise _config_error("event_min_overlap_minutes 必须位于 [1, window_minutes]")
    if cfg.texture_dim != 4:
        raise _config_error("当前料面纹理固定为 4 维低维特征，texture_dim 必须为 4")
    if cfg.validation_anomaly_per_event not in {0, 1}:
        raise _config_error("validation_anomaly_per_event 只能为 0 或 1")

    mapping = cfg.defect_mapping
    if not isinstance(mapping, dict) or set(mapping) != set(DEFAULT_DEFECT_MAPPING):
        raise _config_error("defect_mapping 必须完整包含三类固定异常类型")
    codes: set[str] = set()
    names: set[str] = set()
    for anomaly_type, target in mapping.items():
        if not isinstance(target, dict) or set(target) != {"code", "name"}:
            raise _config_error(f"defect_mapping.{anomaly_type} 必须包含 code 和 name")
        if not str(target["code"]).strip() or not str(target["name"]).strip():
            raise _config_error(f"defect_mapping.{anomaly_type} 的 code/name 不能为空")
        if target["code"] in codes or target["name"] in names:
            raise _config_error("缺陷类别 code/name 必须唯一")
        codes.add(target["code"])
        names.add(target["name"])

    event_rules = cfg.event_rules
    if not isinstance(event_rules, dict) or set(event_rules) != set(DEFAULT_EVENT_RULES):
        raise _config_error("event_rules 必须完整包含三类异常事件的强度规则")
    expected_rule_keys = {
        "temperature_ramp": {
            "rate_min",
            "rate_max",
            "duration_min",
            "duration_max",
        },
        "surface_texture_fluctuation": {
            "frequency_min",
            "frequency_max",
            "amplitude_scale_min",
            "amplitude_scale_max",
            "duration_min",
            "duration_max",
        },
        "pressure_drop": {
            "magnitude_min",
            "magnitude_max",
            "drop_minutes_min",
            "drop_minutes_max",
            "duration_min",
            "duration_max",
        },
    }
    for anomaly_type, rule in event_rules.items():
        if not isinstance(rule, dict) or set(rule) != expected_rule_keys[anomaly_type]:
            raise _config_error(f"event_rules.{anomaly_type} 字段不完整")
        for key, value in rule.items():
            if not isinstance(value, (int, float)) or isinstance(value, bool) or value <= 0:
                raise _config_error(f"event_rules.{anomaly_type}.{key} 必须是正数")
        pair_keys = [key[:-4] for key in rule if key.endswith("_min")]
        for base in pair_keys:
            min_key = f"{base}_min"
            max_key = f"{base}_max"
            if rule[min_key] > rule[max_key]:
                raise _config_error(f"event_rules.{anomaly_type}.{min_key} 不能大于 {max_key}")

    if cfg.epochs < 1:
        raise _config_error("epochs 必须是正整数")
    if cfg.learning_rate <= 0 or cfg.learning_rate > 10:
        raise _config_error("learning_rate 必须位于 (0, 10]")
    if cfg.optimizer != "adam":
        raise _config_error("当前检查点与训练器仅实现 optimizer=adam")
    if not (0 < cfg.adam_beta1 < 1) or not (0 < cfg.adam_beta2 < 1):
        raise _config_error("Adam beta 参数必须位于 (0, 1)")
    if cfg.adam_epsilon <= 0:
        raise _config_error("adam_epsilon 必须为正数")
    if cfg.grad_clip_norm <= 0:
        raise _config_error("grad_clip_norm 必须为正数")
    if cfg.temperature <= 0 or cfg.temperature > 10:
        raise _config_error("temperature 必须位于 (0, 10]")
    if cfg.negative_loss_weight < 0:
        raise _config_error("negative_loss_weight 不能为负")
    if cfg.embedding_dim < 2:
        raise _config_error("embedding_dim 至少为 2")
    if not isinstance(cfg.branch_conv_channels, list) or len(cfg.branch_conv_channels) != 2:
        raise _config_error("branch_conv_channels 必须是两个正整数")
    if any(not isinstance(ch, int) or ch < 4 for ch in cfg.branch_conv_channels):
        raise _config_error("branch_conv_channels 中的通道数必须是至少 4 的整数")
    if cfg.conv_kernel < 1 or cfg.conv_kernel % 2 == 0:
        raise _config_error("conv_kernel 必须是正奇数")
    if cfg.branch_dim < 4 or cfg.fusion_dim < 8 or cfg.projection_hidden < 4:
        raise _config_error("编码器各层宽度过小")
    if cfg.hard_per_anchor < 1:
        raise _config_error("hard_per_anchor 必须是正整数")
    for name in (
        "base_negative_weight",
        "hard_weight_same_kiln_diff",
        "hard_weight_cross_kiln_diff",
        "pseudo_negative_weight",
        "pseudo_suppressed_weight",
    ):
        value = getattr(cfg, name)
        if value < 0 or value > 20:
            raise _config_error(f"{name} 必须位于 [0, 20]")
    if not (0.0 <= cfg.pseudo_suppression_threshold <= 1.0):
        raise _config_error("pseudo_suppression_threshold 必须位于 [0, 1]")
    if cfg.support_top_k < 1:
        raise _config_error("support_top_k 必须是正整数")
    if cfg.vote_power < 0:
        raise _config_error("vote_power 不能为负")
    if cfg.prototype_temperature <= 0 or cfg.prototype_temperature > 10:
        raise _config_error("prototype_temperature 必须位于 (0, 10]")
    if not cfg.hit_at_k or any(k < 1 for k in cfg.hit_at_k):
        raise _config_error("hit_at_k 必须包含正整数")
    if not (0.0 <= cfg.weak_hit_threshold <= 1.0):
        raise _config_error("weak_hit_threshold 必须位于 [0, 1]")
    if not str(cfg.output_dir).strip():
        raise _config_error("output_dir 不能为空")


def config_fingerprint(cfg: Config) -> str:
    payload = asdict(cfg)
    # Runtime/output location and run label do not change the learned task contract.
    payload.pop("output_dir", None)
    payload.pop("run_name", None)
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def load_config(path: str | Path | None) -> Config:
    if path is None:
        cfg = Config()
        validate_config(cfg)
        return cfg

    config_path = Path(path)
    if not config_path.is_file():
        raise BusinessError("E_CONFIG_NOT_FOUND", f"配置文件不存在或不是文件: {config_path}", 2)
    try:
        data: dict[str, Any] = json.loads(config_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise BusinessError("E_CONFIG_INVALID", f"配置 JSON 解析失败: {exc}", 2) from exc
    except OSError as exc:
        raise BusinessError("E_CONFIG_NOT_FOUND", f"配置文件无法读取: {exc}", 2) from exc

    if not isinstance(data, dict):
        raise _config_error("配置根节点必须是 JSON 对象")
    valid_fields = {item.name for item in fields(Config)}
    unknown = sorted(set(data) - valid_fields)
    if unknown:
        raise _config_error(f"配置包含未知字段: {', '.join(unknown)}")
    try:
        cfg = Config(**data)
    except TypeError as exc:
        raise _config_error(f"配置字段类型不匹配: {exc}") from exc
    validate_config(cfg)
    return cfg


def save_config(cfg: Config, path: str | Path) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = asdict(cfg)
    payload["config_fingerprint"] = config_fingerprint(cfg)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
