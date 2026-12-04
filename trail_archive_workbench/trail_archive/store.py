"""按页面标识持久化各层产物，并管理掩膜版本供追溯。"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import PAGES_DIR
from .imaging import read_json, sha256_file, write_json


def page_dir(page_id: str) -> Path:
    path = PAGES_DIR / page_id
    for sub in ("masks", "layers", "stats", "decisions", "reports"):
        (path / sub).mkdir(parents=True, exist_ok=True)
    return path


def registry_path(page_id: str) -> Path:
    return page_dir(page_id) / "mask_versions.json"


def load_registry(page_id: str) -> dict[str, Any]:
    path = registry_path(page_id)
    if not path.exists():
        return {"page_id": page_id, "current_version": 0, "versions": []}
    return read_json(path)


def current_version(page_id: str) -> int:
    return int(load_registry(page_id).get("current_version", 0))


def version_label(page_id: str, version: int | None = None) -> str:
    n = current_version(page_id) if version is None else version
    return f"v{n}"


def register_run(page_id: str, params: dict[str, Any], artifacts: dict[str, Path]) -> int:
    """登记一次处理运行的掩膜版本，返回版本号；artifact 路径计算 sha256。"""
    reg = load_registry(page_id)
    n = int(reg.get("current_version", 0)) + 1
    entry = {
        "version_num": n,
        "version": f"v{n}",
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "params": params,
        "artifacts": {
            name: {
                "path": str(path.relative_to(PAGES_DIR.parent.parent)),
                "sha256": sha256_file(path) if Path(path).exists() else None,
                "bytes": Path(path).stat().st_size if Path(path).exists() else 0,
            }
            for name, path in artifacts.items()
        },
    }
    reg.setdefault("versions", []).append(entry)
    reg["current_version"] = n
    reg["page_id"] = page_id
    write_json(registry_path(page_id), reg)
    return n


def iter_page_reports() -> list[dict[str, Any]]:
    """收集所有页面的最新误差报告（按 page_id 排序）。"""
    reports: list[dict[str, Any]] = []
    if not PAGES_DIR.exists():
        return reports
    for pdir in sorted(PAGES_DIR.iterdir()):
        rdir = pdir / "reports"
        if not rdir.is_dir():
            continue
        files = sorted(rdir.glob("error_report_v*.json"))
        if files:
            reports.append(read_json(files[-1]))
    reports.sort(key=lambda r: r.get("page_id", ""))
    return reports
