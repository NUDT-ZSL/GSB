"""本地结果目录、JSON 落盘与运行索引/回查。"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

from .errors import QueryTargetNotFoundError, ResultIOError


def now_stamp() -> str:
    return datetime.now().strftime("%Y%m%d_%H%M%S")


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def make_run_id(prefix: str = "run") -> str:
    return f"{prefix}_{now_stamp()}_{uuid.uuid4().hex[:8]}"


def json_default(value: Any) -> Any:
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating,)):
        return float(value)
    if isinstance(value, np.ndarray):
        return value.tolist()
    if isinstance(value, (np.bool_,)):
        return bool(value)
    if isinstance(value, Path):
        return str(value)
    raise TypeError(f"不可 JSON 序列化的类型: {type(value)!r}")


def write_json(path: str | Path, payload: Any) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open("w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2, default=json_default)
            handle.write("\n")
    except OSError as exc:
        raise ResultIOError(
            f"结果文件写入失败: {path}: {exc}",
            details={"path": str(path)},
        ) from exc
    return path


def read_json(path: str | Path) -> Any:
    path = Path(path)
    try:
        with path.open("r", encoding="utf-8") as handle:
            return json.load(handle)
    except FileNotFoundError as exc:
        raise QueryTargetNotFoundError(
            f"结果文件不存在: {path}",
            details={"path": str(path)},
        ) from exc
    except (OSError, json.JSONDecodeError) as exc:
        raise ResultIOError(
            f"结果文件读取失败: {path}: {exc}",
            details={"path": str(path)},
        ) from exc


class ResultStore:
    """管理 ``results/`` 下的运行目录与全局回查索引。"""

    INDEX_NAME = "index.json"

    def __init__(self, results_dir: str | Path = "results") -> None:
        self.root = Path(results_dir)
        self.runs_dir = self.root / "runs"
        self.experiments_dir = self.root / "experiments"
        self.acceptance_dir = self.root / "acceptance"
        self.data_dir = self.root / "data"
        for directory in (self.root, self.runs_dir, self.experiments_dir,
                          self.acceptance_dir, self.data_dir):
            directory.mkdir(parents=True, exist_ok=True)
        self.index_path = self.root / self.INDEX_NAME
        self._index = self._load_index()

    def _load_index(self) -> list[dict[str, Any]]:
        if not self.index_path.exists():
            return []
        try:
            data = json.loads(self.index_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return []
        if isinstance(data, dict) and isinstance(data.get("records"), list):
            return data["records"]
        if isinstance(data, list):
            return data
        return []

    def save_index(self) -> None:
        write_json(self.index_path, {
            "updated_at": utc_now_iso(),
            "record_count": len(self._index),
            "records": self._index,
        })

    def add_index_record(self, record: dict[str, Any]) -> dict[str, Any]:
        record = {"indexed_at": utc_now_iso(), **record}
        self._index.append(record)
        self.save_index()
        return record

    @property
    def records(self) -> list[dict[str, Any]]:
        return list(self._index)

    def find_records(
        self,
        *,
        run_id: str | None = None,
        seed_ratio: float | None = None,
        prop_rounds: int | None = None,
        experiment_id: str | None = None,
        kind: str | None = None,
    ) -> list[dict[str, Any]]:
        matches: list[dict[str, Any]] = []
        for record in self._index:
            if run_id is not None and record.get("run_id") != run_id:
                continue
            if experiment_id is not None and record.get("experiment_id") != experiment_id:
                continue
            if kind is not None and record.get("kind") != kind:
                continue
            if seed_ratio is not None:
                value = record.get("seed_ratio")
                if value is None or abs(float(value) - float(seed_ratio)) > 1e-9:
                    continue
            if prop_rounds is not None:
                value = record.get("prop_rounds")
                if value is None or int(value) != int(prop_rounds):
                    continue
            matches.append(record)
        matches.sort(key=lambda r: r.get("indexed_at", ""), reverse=True)
        return matches

    def resolve_run_dir(
        self,
        *,
        run_id: str | None = None,
        seed_ratio: float | None = None,
        prop_rounds: int | None = None,
        experiment_id: str | None = None,
    ) -> tuple[dict[str, Any], Path]:
        records = self.find_records(
            run_id=run_id,
            seed_ratio=seed_ratio,
            prop_rounds=prop_rounds,
            experiment_id=experiment_id,
        )
        if not records:
            keys = {
                "run_id": run_id,
                "seed_ratio": seed_ratio,
                "prop_rounds": prop_rounds,
                "experiment_id": experiment_id,
            }
            raise QueryTargetNotFoundError(
                "没有找到匹配的运行记录，请先运行 `python main.py run` 或 `experiment`",
                details={"query_keys": {k: v for k, v in keys.items() if v is not None}},
            )
        record = records[0]
        run_dir = Path(record["dir"])
        if not run_dir.is_absolute():
            run_dir = (self.root.parent / run_dir).resolve() if not run_dir.exists() else run_dir.resolve()
        if not run_dir.exists():
            alt = self.root / "runs" / Path(record["dir"]).name
            if alt.exists():
                run_dir = alt
            else:
                raise QueryTargetNotFoundError(
                    f"索引记录指向的结果目录不存在: {record['dir']}",
                    details={"run_id": record.get("run_id"), "dir": record["dir"]},
                )
        return record, run_dir


ARTIFACT_FILES = {
    "manifest": "run_manifest.json",
    "adoption": None,
    "residuals": "propagation_residuals.json",
    "classifier": "classifier_final.json",
    "predictions": "predictions.json",
    "summary": "summary.json",
    "metrics": "metrics.json",
    "matrix": "experiment_matrix.json",
    "preprocess": "data_preprocess.json",
    "removed": "removed_rows.json",
}


def load_artifact(run_dir: Path, artifact: str, round_no: int | None = None) -> Any:
    if artifact == "adoption":
        if round_no is None:
            manifest_path = run_dir / "run_manifest.json"
            if manifest_path.exists():
                manifest = read_json(manifest_path)
                return {
                    "artifact": "adoption_rounds_index",
                    "rounds": manifest.get("adoption_rounds", []),
                }
            files = sorted(run_dir.glob("adoption_round_*.json"))
            return {"artifact": "adoption_rounds_index",
                    "rounds": [read_json(p)["round_summary"] for p in files]}
        path = run_dir / f"adoption_round_{int(round_no)}.json"
        return read_json(path)
    filename = ARTIFACT_FILES.get(artifact)
    if filename is None:
        raise QueryTargetNotFoundError(
            f"未知产物类型 {artifact!r}，可选: {sorted(ARTIFACT_FILES)}",
            details={"artifact": artifact},
        )
    return read_json(run_dir / filename)
