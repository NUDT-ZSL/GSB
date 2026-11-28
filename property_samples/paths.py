from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class PipelinePaths:
    root: Path

    @classmethod
    def from_root(cls, value: str | Path) -> "PipelinePaths":
        return cls(Path(value).expanduser().resolve())

    @property
    def inputs_dir(self) -> Path:
        return self.root / "inputs"

    @property
    def tickets(self) -> Path:
        return self.inputs_dir / "tickets.jsonl"

    @property
    def ledger(self) -> Path:
        return self.inputs_dir / "ledger.jsonl"

    @property
    def events(self) -> Path:
        return self.inputs_dir / "events.jsonl"

    @property
    def manifest(self) -> Path:
        return self.inputs_dir / "manifest.json"

    @property
    def state_dir(self) -> Path:
        return self.root / "state"

    @property
    def current_state(self) -> Path:
        return self.state_dir / "current.json"

    @property
    def initial_state(self) -> Path:
        return self.state_dir / "initial.json"

    def revision_state(self, revision: int) -> Path:
        return self.state_dir / f"revision-{revision:04d}.json"

    @property
    def batches_dir(self) -> Path:
        return self.root / "batches"

    def revision_batch(self, revision: int) -> Path:
        return self.batches_dir / f"revision-{revision:04d}.jsonl"

    @property
    def latest_batch(self) -> Path:
        return self.batches_dir / "latest.jsonl"

    @property
    def reports_dir(self) -> Path:
        return self.root / "reports"

    def revision_report(self, revision: int) -> Path:
        return self.reports_dir / f"recompute-{revision:04d}.json"

    def revision_traceability(self, revision: int) -> Path:
        return self.reports_dir / f"traceability-{revision:04d}.jsonl"

    @property
    def generation_report(self) -> Path:
        return self.reports_dir / "generation.json"

    @property
    def recompute_report(self) -> Path:
        return self.reports_dir / "recompute.json"

    @property
    def progress_report(self) -> Path:
        return self.reports_dir / "recompute_progress.json"

    @property
    def traceability(self) -> Path:
        return self.reports_dir / "traceability.jsonl"

    @property
    def verification_report(self) -> Path:
        return self.reports_dir / "verification.json"

    @property
    def checkpoints_dir(self) -> Path:
        return self.root / "checkpoints"

    @property
    def session_checkpoint(self) -> Path:
        return self.checkpoints_dir / "recompute_session.json"

    @property
    def batch_commits_dir(self) -> Path:
        return self.checkpoints_dir / "batches"

    def batch_commit(self, session_id: str, index: int) -> Path:
        return self.batch_commits_dir / f"{session_id[:12]}-{index:04d}.json"

    def prepare(self) -> None:
        for directory in (
            self.inputs_dir,
            self.state_dir,
            self.batches_dir,
            self.reports_dir,
            self.checkpoints_dir,
            self.batch_commits_dir,
        ):
            directory.mkdir(parents=True, exist_ok=True)
