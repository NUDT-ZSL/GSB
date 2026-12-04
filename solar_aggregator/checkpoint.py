"""Versioned, atomic and stale-writer-safe checkpoints."""

from __future__ import annotations

import copy
import json
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from .canonical import atomic_write_bytes, canonical_bytes, read_json


CHECKPOINT_VERSION = 2


class CheckpointError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class CheckpointStore:
    """A whole-file checkpoint store.

    Every replacement is atomic.  The stored generation is checked under an
    advisory lock, so a delayed process holding an older snapshot cannot
    overwrite progress produced by a newer process.
    """

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.lock_path = self.path.with_suffix(self.path.suffix + ".lock")

    @contextmanager
    def _locked(self) -> Iterator[None]:
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        with self.lock_path.open("a+b") as lock_handle:
            try:
                import fcntl
            except ImportError:  # pragma: no cover - Linux is the target
                yield
                return
            fcntl.flock(lock_handle.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(lock_handle.fileno(), fcntl.LOCK_UN)

    def _read_current_generation(self) -> int:
        if not self.path.exists():
            return 0
        try:
            current = read_json(self.path)
        except (OSError, json.JSONDecodeError) as exc:
            raise CheckpointError(
                "E_CHECKPOINT_CORRUPT", f"cannot read checkpoint: {exc}"
            ) from exc
        if not isinstance(current, dict):
            raise CheckpointError("E_CHECKPOINT_CORRUPT", "checkpoint is not an object")
        version = current.get("checkpoint_version")
        if version != CHECKPOINT_VERSION:
            raise CheckpointError(
                "E_CHECKPOINT_VERSION",
                f"checkpoint version {version!r} is not supported "
                f"(expected {CHECKPOINT_VERSION})",
            )
        generation = current.get("generation")
        if isinstance(generation, bool) or not isinstance(generation, int) or generation < 1:
            raise CheckpointError(
                "E_CHECKPOINT_CORRUPT", "invalid checkpoint generation"
            )
        return generation

    def load(
        self,
        *,
        expected_scenario_fingerprint: str | None = None,
    ) -> dict[str, Any]:
        if not self.path.exists():
            raise CheckpointError(
                "E_CHECKPOINT_MISSING", f"checkpoint does not exist: {self.path}"
            )
        try:
            state = read_json(self.path)
        except (OSError, json.JSONDecodeError) as exc:
            raise CheckpointError(
                "E_CHECKPOINT_CORRUPT", f"cannot read checkpoint: {exc}"
            ) from exc
        if not isinstance(state, dict):
            raise CheckpointError("E_CHECKPOINT_CORRUPT", "checkpoint is not an object")
        version = state.get("checkpoint_version")
        if version != CHECKPOINT_VERSION:
            raise CheckpointError(
                "E_CHECKPOINT_VERSION",
                f"checkpoint version {version!r} is not supported "
                f"(expected {CHECKPOINT_VERSION})",
            )
        if expected_scenario_fingerprint is not None:
            actual = state.get("scenario_fingerprint")
            if actual != expected_scenario_fingerprint:
                raise CheckpointError(
                    "E_CHECKPOINT_SCENARIO_MISMATCH",
                    "checkpoint scenario fingerprint does not match current scenario",
                )
        return state

    def save(
        self,
        state: dict[str, Any],
        *,
        expected_generation: int,
        scenario_fingerprint: str,
    ) -> int:
        with self._locked():
            current_generation = self._read_current_generation()
            if current_generation != expected_generation:
                raise CheckpointError(
                    "E_CHECKPOINT_STALE",
                    "refusing to overwrite checkpoint: "
                    f"expected generation {expected_generation}, "
                    f"found {current_generation}",
                )
            if self.path.exists():
                current = read_json(self.path)
                current_fingerprint = current.get("scenario_fingerprint")
                if current_fingerprint != scenario_fingerprint:
                    raise CheckpointError(
                        "E_CHECKPOINT_SCENARIO_MISMATCH",
                        "refusing to replace checkpoint from a different scenario",
                    )
            payload = copy.deepcopy(state)
            payload["checkpoint_version"] = CHECKPOINT_VERSION
            payload["generation"] = current_generation + 1
            payload["scenario_fingerprint"] = scenario_fingerprint
            atomic_write_bytes(self.path, canonical_bytes(payload))
            return current_generation + 1

    def inspect(self) -> dict[str, Any]:
        if not self.path.exists():
            return {
                "exists": False,
                "path": str(self.path),
                "checkpoint_version": CHECKPOINT_VERSION,
            }
        state = self.load()
        return {
            "exists": True,
            "path": str(self.path),
            "checkpoint_version": state.get("checkpoint_version"),
            "generation": state.get("generation"),
            "scenario": state.get("scenario"),
            "last_completed_tick": state.get("last_completed_tick"),
            "scenario_fingerprint": state.get("scenario_fingerprint"),
        }

