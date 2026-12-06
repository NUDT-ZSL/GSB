"""工作区路径与固定种子样本配置加载。"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Optional

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG = REPO_ROOT / "samples" / "seed_config.json"


def load_json(path: Path | str) -> Any:
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def dump_json(path: Path | str, payload: Any) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=False)
        handle.write("\n")
    return path


def discover_config(explicit: Optional[str] = None) -> Path:
    if explicit:
        path = Path(explicit)
        if not path.is_absolute():
            path = REPO_ROOT / path
        if not path.exists():
            raise FileNotFoundError(f"找不到样本配置: {path}")
        return path
    if DEFAULT_CONFIG.exists():
        return DEFAULT_CONFIG
    candidates = sorted((REPO_ROOT / "samples").glob("*/seed_config.json"))
    if len(candidates) == 1:
        return candidates[0]
    if not candidates:
        raise FileNotFoundError("samples/ 下没有任何 seed_config.json")
    raise FileNotFoundError(f"存在多个样本配置，请用 --config 指定: {candidates}")


@dataclass(frozen=True)
class BundlePaths:
    config_path: Path
    config: Dict[str, Any]
    sample_dir: Path
    manifest_path: Path
    volumes_path: Path
    events_path: Path
    truth_path: Path
    store_root: Path
    output_dir: Path
    ledger_dir: Path
    ledger_path: Path
    work_dir: Path
    local_shard_dir: Path
    local_part_dir: Path


def load_bundle(config_path: Optional[str] = None) -> BundlePaths:
    cfg_path = discover_config(config_path)
    config = load_json(cfg_path)
    version = config["param_version"]
    sample_dir = (REPO_ROOT / config["sample_dir"]).resolve()
    output_dir = (REPO_ROOT / config["output_dir"]).resolve()
    ledger_dir = (REPO_ROOT / config["ledger_dir"]).resolve()
    work_dir = (REPO_ROOT / config["work_dir"]).resolve()
    return BundlePaths(
        config_path=cfg_path.resolve(),
        config=config,
        sample_dir=sample_dir,
        manifest_path=sample_dir / "manifest.json",
        volumes_path=sample_dir / "volumes.json",
        events_path=sample_dir / "events.json",
        truth_path=sample_dir / "truth.json",
        store_root=sample_dir / "volume_store",
        output_dir=output_dir,
        ledger_dir=ledger_dir,
        ledger_path=ledger_dir / f"{version}.json",
        work_dir=work_dir,
        local_shard_dir=work_dir / "local" / "shards",
        local_part_dir=work_dir / "local" / "parts",
    )
