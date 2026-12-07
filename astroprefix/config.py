"""Shared constants, paths, and deterministic serialization helpers."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

APP_VERSION = "1.0.0"

CATEGORIES = ("galaxy", "globular_cluster", "planetary_nebula")

CATEGORY_LABELS = {
    "galaxy": "星系",
    "globular_cluster": "球状星团",
    "planetary_nebula": "行星状星云",
}

CONFUSION_PAIRS = (
    ("galaxy", "globular_cluster"),
    ("galaxy", "planetary_nebula"),
    ("globular_cluster", "planetary_nebula"),
)

PAIR_KEYS = tuple(f"{left}__{right}" for left, right in CONFUSION_PAIRS)

SITES = (
    ("site_01", "漠河观测站"),
    ("site_02", "兴隆观测站"),
    ("site_03", "丽江观测站"),
    ("site_04", "南山观测站"),
    ("site_05", "紫金山观测站"),
    ("site_06", "阿里观测站"),
    ("site_07", "冷湖观测站"),
    ("site_08", "稻城观测站"),
)

SITE_CODES = tuple(code for code, _ in SITES)
SITE_NAMES = dict(SITES)
SITE_INDEX = {code: index for index, code in enumerate(SITE_CODES)}

CATEGORY_INDEX = {name: index for index, name in enumerate(CATEGORIES)}

DEFAULT_SEED = 20261208
DEFAULT_VAL_FRACTION = 0.3
MAX_PREFIX_LENGTH = 24
MAX_TEXT_TOKENS = 72


def project_root() -> Path:
    return Path(__file__).resolve().parents[1]


def data_dir(workspace: Path | None = None) -> Path:
    return (workspace or project_root()) / "data"


def results_dir(workspace: Path | None = None) -> Path:
    return (workspace or project_root()) / "results"


def dataset_path(seed: int, workspace: Path | None = None) -> Path:
    return data_dir(workspace) / f"star_observations.seed-{seed}.jsonl"


def dataset_manifest_path(seed: int, workspace: Path | None = None) -> Path:
    return data_dir(workspace) / f"dataset_manifest.seed-{seed}.json"


def vocab_path(seed: int, workspace: Path | None = None) -> Path:
    return data_dir(workspace) / f"vocab.seed-{seed}.json"


def split_path(seed: int, workspace: Path | None = None) -> Path:
    return data_dir(workspace) / f"split.seed-{seed}.json"


def split_markdown_path(seed: int, workspace: Path | None = None) -> Path:
    return data_dir(workspace) / f"split.seed-{seed}.md"


def canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def sha256_bytes(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def sha256_json(value: Any) -> str:
    return sha256_bytes(canonical_json(value).encode("utf-8"))


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        indent=2,
        allow_nan=False,
    )
    path.write_text(text + "\n", encoding="utf-8")


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def code_fingerprint() -> str:
    digest = hashlib.sha256()
    package_dir = Path(__file__).resolve().parent
    for path in sorted(package_dir.glob("*.py")):
        digest.update(path.name.encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()

