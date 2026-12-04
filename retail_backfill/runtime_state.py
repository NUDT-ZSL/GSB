"""Workspace paths and restart/version-mismatch preparation."""

from __future__ import annotations

import os
import shutil
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .analysis import analyze_bundle
from .checkpoint import CheckpointStore
from .errors import (
    E_CHECKPOINT_VERSION_MISMATCH,
    E_INPUT_NOT_FOUND,
    E_STATE_INCONSISTENT,
    BusinessError,
)
from .model import InputBundle
from .repository import Repository


@dataclass(frozen=True)
class RuntimePaths:
    root: Path
    db_path: Path
    checkpoint_path: Path
    reports_dir: Path
    archive_dir: Path

    @classmethod
    def create(cls, workdir: str | Path) -> "RuntimePaths":
        root = Path(workdir)
        paths = cls(
            root=root,
            db_path=root / "state" / "backfill.db",
            checkpoint_path=root / "checkpoints" / "checkpoint.json",
            reports_dir=root / "reports",
            archive_dir=root / "archive",
        )
        paths.db_path.parent.mkdir(parents=True, exist_ok=True)
        paths.checkpoint_path.parent.mkdir(parents=True, exist_ok=True)
        paths.reports_dir.mkdir(parents=True, exist_ok=True)
        paths.archive_dir.mkdir(parents=True, exist_ok=True)
        return paths


def _archive_state(paths: RuntimePaths, reason: str) -> Path:
    archive = paths.archive_dir / f"{reason}-{time.strftime('%Y%m%d%H%M%S')}-{os.getpid()}"
    archive.mkdir(parents=True, exist_ok=True)
    for candidate in (
        paths.db_path,
        paths.db_path.with_suffix(".db-wal"),
        paths.db_path.with_suffix(".db-shm"),
        paths.checkpoint_path,
    ):
        if candidate.exists():
            shutil.move(str(candidate), str(archive / candidate.name))
    return archive


def _initial_checkpoint(repo: Repository, checkpoint: CheckpointStore, bundle: InputBundle, run_id: str) -> None:
    checkpoint.write(
        {
            "run_id": run_id,
            "input_fingerprint": bundle.fingerprint,
            "last_committed_batch_seq": 0,
            "last_batch_id": None,
            "logical_clock": 0.0,
            "run_status": "RUNNING",
            "completed": False,
            "ledger_totals": {
                "budget_cap": bundle.policy.read_budget_bytes,
                "frozen_balance": 0,
                "consumed_total": 0,
                "available": bundle.policy.read_budget_bytes,
            },
            "applied_event_seqs": [],
        }
    )


def prepare_runtime(
    bundle: InputBundle,
    workdir: str | Path,
    *,
    restart: bool = False,
) -> tuple[Repository, CheckpointStore, dict[str, Any]]:
    paths = RuntimePaths.create(workdir)
    checkpoint = CheckpointStore(paths.checkpoint_path)
    notice: dict[str, Any] = {"mode": "fresh", "notices": []}

    if restart:
        archive = _archive_state(paths, "manual-restart")
        notice["mode"] = "restart"
        notice["archived_state"] = str(archive)

    if not restart and checkpoint.exists():
        try:
            checkpoint_data = checkpoint.read()
        except BusinessError as exc:
            if exc.code == E_CHECKPOINT_VERSION_MISMATCH:
                archive = _archive_state(paths, "version-mismatch")
                notice["mode"] = "recomputed_after_version_mismatch"
                notice["archived_state"] = str(archive)
                notice["notices"].append(
                    {
                        "code": E_CHECKPOINT_VERSION_MISMATCH,
                        "message": exc.message,
                        "details": exc.details,
                        "action": "旧检查点与 SQLite 状态已归档，使用当前版本整段重算",
                    }
                )
            else:
                raise
        else:
            if checkpoint_data.get("input_fingerprint") != bundle.fingerprint:
                raise BusinessError(
                    E_STATE_INCONSISTENT,
                    "检查点对应的原始样本指纹与当前输入不一致，拒绝混用状态",
                    details={
                        "checkpoint_fingerprint": checkpoint_data.get("input_fingerprint"),
                        "current_fingerprint": bundle.fingerprint,
                    },
                )
            if not paths.db_path.is_file():
                raise BusinessError(
                    E_STATE_INCONSISTENT,
                    "检查点存在但 SQLite 数据库文件缺失",
                    details={"db_path": str(paths.db_path)},
                )
            repo = Repository(paths.db_path)
            global_state = repo.global_state()
            if int(global_state["last_committed_batch_seq"]) != int(checkpoint_data["last_committed_batch_seq"]):
                raise BusinessError(
                    E_STATE_INCONSISTENT,
                    "检查点全局批次序号与 SQLite 不一致",
                    details={
                        "checkpoint_seq": checkpoint_data["last_committed_batch_seq"],
                        "sqlite_seq": global_state["last_committed_batch_seq"],
                    },
                )
            notice["mode"] = "resumed"
            notice["last_committed_batch_seq"] = global_state["last_committed_batch_seq"]
            return repo, checkpoint, notice

    if not paths.db_path.is_file():
        repo = Repository(paths.db_path)
        analysis = analyze_bundle(bundle)
        run_id = f"run-{bundle.fingerprint[:12]}"
        repo.initialize(bundle, analysis, run_id)
        _initial_checkpoint(repo, checkpoint, bundle, run_id)
        notice["run_id"] = run_id
        return repo, checkpoint, notice

    # A database without a checkpoint is treated as a recoverable commit log;
    # rebuild the derivative checkpoint from SQLite's last complete point.
    repo = Repository(paths.db_path)
    run_id = repo.get_meta("run_id", f"run-{bundle.fingerprint[:12]}") or f"run-{bundle.fingerprint[:12]}"
    global_state = repo.global_state()
    checkpoint.write(
        {
            "run_id": run_id,
            "input_fingerprint": bundle.fingerprint,
            "last_committed_batch_seq": global_state["last_committed_batch_seq"],
            "last_batch_id": global_state["last_batch_id"],
            "logical_clock": global_state["logical_clock"],
            "run_status": global_state["run_status"],
            "completed": global_state["run_status"] == "COMPLETED",
            "ledger_totals": repo.rebuild_ledger().totals(),
            "applied_event_seqs": sorted(repo.applied_event_seqs()),
            "rebuilt_from_sqlite": True,
        }
    )
    notice["mode"] = "checkpoint_rebuilt_from_sqlite"
    notice["last_committed_batch_seq"] = global_state["last_committed_batch_seq"]
    return repo, checkpoint, notice


def require_input_dir(path: str | Path) -> Path:
    input_path = Path(path)
    if not input_path.is_dir():
        raise BusinessError(E_INPUT_NOT_FOUND, f"输入目录不存在: {input_path}", details={"path": str(input_path)})
    return input_path
