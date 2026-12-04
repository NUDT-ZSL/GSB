import copy
import json
from pathlib import Path

from .errors import ConfigError


DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent.parent / "config" / "default.json"


def _deep_merge(base, override):
    result = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


def load_config(path=None):
    if path is None:
        return json.loads(DEFAULT_CONFIG_PATH.read_text(encoding="utf-8"))
    path = Path(path)
    if not path.exists():
        raise ConfigError(f"配置文件不存在：{path}", code="E_CONFIG_NOT_FOUND")
    try:
        user_config = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ConfigError(
            f"配置文件不是合法 JSON：{path}（第 {exc.lineno} 行，第 {exc.colno} 列）",
            code="E_CONFIG_JSON",
        ) from exc
    base = json.loads(DEFAULT_CONFIG_PATH.read_text(encoding="utf-8"))
    return _deep_merge(base, user_config)


def resolve_path(value, project_root):
    path = Path(value)
    if path.is_absolute():
        return path
    return Path(project_root) / path
