"""可复现运行清单的读写与完整性校验。"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from .errors import ManifestError


def file_sha256(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 16), b""):
            digest.update(chunk)
    return digest.hexdigest()


def build_manifest(
    *,
    run_name: str,
    mode: str,
    config: dict,
    model_config: dict,
    data_files: dict[str, str],
    seed: int,
    freeze_base: bool,
    trainable_parameters: list[str],
    parameter_counts: dict[str, int],
    initial_state_sha256: str,
    load_summary: dict,
    results: dict,
) -> dict:
    return {
        "manifest_version": 1,
        "run_name": run_name,
        "mode": mode,
        "seed": seed,
        "freeze_base": freeze_base,
        "base_model_status": "frozen" if freeze_base else "updated",
        "train_config": config,
        "model_config": model_config,
        "trainable_parameters": trainable_parameters,
        "parameter_counts": parameter_counts,
        "initial_model_state_sha256": initial_state_sha256,
        "data_files": {
            name: {"path": path, "sha256": file_sha256(path)} for name, path in data_files.items()
        },
        "load_summary": load_summary,
        "results": results,
    }


def save_manifest(manifest: dict, path: str | Path) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")


def load_manifest(path: str | Path) -> dict:
    file_path = Path(path)
    if not file_path.exists():
        raise ManifestError(f"运行清单不存在: {file_path}")
    try:
        manifest = json.loads(file_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ManifestError(f"运行清单不是合法 JSON: {exc.msg}") from exc
    if manifest.get("manifest_version") != 1:
        raise ManifestError("运行清单版本不受支持，期望 manifest_version=1")
    return manifest


def verify_data_hashes(manifest: dict, root: str | Path | None = None) -> dict[str, str]:
    root = Path(root) if root else Path.cwd()
    mismatches: list[str] = []
    actual: dict[str, str] = {}
    for name, entry in manifest["data_files"].items():
        candidate = Path(entry["path"])
        if not candidate.is_absolute() and not candidate.exists():
            candidate = root / candidate
        if not candidate.exists():
            raise ManifestError(f"清单引用的数据文件缺失: {entry['path']}")
        actual[name] = file_sha256(candidate)
        if actual[name] != entry["sha256"]:
            mismatches.append(f"{name}: 期望 {entry['sha256'][:12]} 实际 {actual[name][:12]}")
    if mismatches:
        raise ManifestError("数据文件哈希与清单不一致: " + "; ".join(mismatches))
    return actual
