"""Crash-safe single-file persistence using write, fsync and atomic rename."""

from __future__ import annotations

import json
import os
import signal
import tempfile
from pathlib import Path
from typing import Any, Callable, Mapping


class StorageError(RuntimeError):
    pass


class FileStore:
    """Persist one complete engine state image per successful commit.

    The single state image contains every agent view and snapshot baseline.  A
    commit never exposes a partially applied event batch: the replacement file
    is fully fsynced before the atomic ``os.replace``.  A SIGKILL before that
    point leaves the previous committed image untouched.
    """

    def __init__(
        self,
        state_dir: str | Path,
        *,
        state_filename: str = "committed_state.json",
        fault_hook: Callable[[str], None] | None = None,
    ) -> None:
        self.state_dir = Path(state_dir)
        self.state_path = (
            self.state_dir / state_filename
            if self.state_dir.suffix.lower() != ".json"
            else self.state_dir
        )
        if self.state_path == self.state_dir:
            self.state_dir = self.state_path.parent
        self.fault_hook = fault_hook

    def load(self) -> dict[str, Any] | None:
        if not self.state_path.exists():
            return None
        try:
            with self.state_path.open("r", encoding="utf-8") as handle:
                value = json.load(handle)
        except json.JSONDecodeError as exc:
            raise StorageError(
                f"committed state is not valid JSON: {self.state_path}: {exc}"
            ) from exc
        except OSError as exc:
            raise StorageError(
                f"cannot read committed state {self.state_path}: {exc}"
            ) from exc
        if not isinstance(value, Mapping):
            raise StorageError(
                f"committed state must be a JSON object: {self.state_path}"
            )
        return dict(value)

    def commit(
        self,
        state: Mapping[str, Any],
        *,
        fault_stage: str | None = None,
    ) -> int:
        self.state_dir.mkdir(parents=True, exist_ok=True)
        payload = (
            json.dumps(
                state,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            )
            + "\n"
        ).encode("utf-8")

        temp_path: Path | None = None
        try:
            descriptor, raw_temp_path = tempfile.mkstemp(
                prefix=f".{self.state_path.name}.",
                suffix=".tmp",
                dir=str(self.state_dir),
            )
            temp_path = Path(raw_temp_path)
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())

            self._fault("after_temp_write", fault_stage)
            os.replace(temp_path, self.state_path)
            temp_path = None
            self._fsync_directory()
            self._fault("after_replace", fault_stage)
            return int(state.get("commit_seq", 0))
        except BaseException:
            if temp_path is not None:
                try:
                    temp_path.unlink()
                except FileNotFoundError:
                    pass
                except OSError:
                    pass
            raise

    def _fault(self, stage: str, explicit_stage: str | None) -> None:
        configured = explicit_stage or os.environ.get(
            "ENDPOINT_KERNEL_FAULT_STAGE"
        )
        if configured and configured == stage:
            if self.fault_hook is not None:
                self.fault_hook(stage)
            # Deliberately emulate an abrupt process termination.  This path is
            # opt-in and exists for the crash-recovery acceptance test.
            os.kill(os.getpid(), signal.SIGKILL)

    def _fsync_directory(self) -> None:
        try:
            descriptor = os.open(str(self.state_dir), os.O_RDONLY)
        except OSError:
            return
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
