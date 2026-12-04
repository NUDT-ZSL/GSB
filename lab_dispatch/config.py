import json
import os
from pathlib import Path
from typing import Any


class ConfigError(RuntimeError):
    pass


def load_config(path: str | Path) -> dict[str, Any]:
    config_path = Path(path).expanduser().resolve()
    if not config_path.is_file():
        raise ConfigError(f"配置文件不存在: {config_path}")
    try:
        config = json.loads(config_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ConfigError(f"配置文件 JSON 非法: {config_path}:{exc.lineno}: {exc.msg}") from exc
    if not isinstance(config, dict):
        raise ConfigError("配置根节点必须是 JSON 对象")
    config["_config_path"] = str(config_path)
    config["_base_dir"] = str(config_path.parent)
    return config


def resolve_path(config: dict[str, Any], key: str, override: str | Path | None = None) -> Path:
    if override is not None and str(override) != "":
        return Path(override).expanduser().resolve()
    raw_path = config.get("paths", {}).get(key)
    if not raw_path:
        raise ConfigError(f"配置缺少 paths.{key}")
    path = Path(str(raw_path))
    if path.is_absolute():
        return path
    return Path(config["_base_dir"]) / path


def ensure_parent(path: str | Path) -> Path:
    resolved = Path(path).expanduser().resolve()
    resolved.parent.mkdir(parents=True, exist_ok=True)
    return resolved


def ensure_writable_directory(path: str | Path) -> Path:
    directory = Path(path).expanduser().resolve()
    directory.mkdir(parents=True, exist_ok=True)
    if not os.access(directory, os.W_OK):
        raise ConfigError(f"数据目录不可写: {directory}")
    return directory
