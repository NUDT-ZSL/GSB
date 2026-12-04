"""Application orchestration for in-memory and SQLite-backed runs."""

from __future__ import annotations

import os
import signal
from pathlib import Path
from typing import Any

from .analysis import build_result
from .engine import SchedulerEngine
from .report import write_result_files
from .storage import SchedulerStore, remove_database_files


def run_in_memory(bundle: dict[str, Any], max_rounds: int | None = None) -> tuple[SchedulerEngine, dict[str, Any]]:
    engine = SchedulerEngine(bundle)
    engine.run_to_completion(max_rounds=max_rounds)
    result = build_result(engine)
    return engine, result


def run_with_sqlite(
    bundle: dict[str, Any],
    db_path: Path | str,
    run_id: str,
    out_dir: Path | str | None = None,
    max_rounds: int | None = None,
    fault: tuple[str, int] | None = None,
    reset_database: bool = True,
) -> dict[str, Any]:
    if reset_database:
        remove_database_files(db_path)

    store = SchedulerStore(db_path)
    try:
        engine = SchedulerEngine(bundle)
        engine.state["run_id"] = run_id
        store.initialize_run(run_id, bundle, engine.state)

        while not engine.state["finished"]:
            current_round = int(engine.state["current_round"])
            engine.step()

            if fault is not None and fault[0] == "crash_before_commit" and fault[1] == current_round:
                # Deliberately exit before the round transaction/checkpoint.
                os._exit(137)

            store.commit_round(engine, run_id)

            if fault is not None and fault[0] == "kill_after_round" and int(
                engine.state["current_round"]
            ) == fault[1]:
                # Hard interruption immediately after a committed checkpoint.
                os.kill(os.getpid(), signal.SIGKILL)

            if max_rounds is not None and int(engine.state["current_round"]) >= max_rounds:
                break

        if engine.state["finished"]:
            result = build_result(engine, run_id=run_id)
            store.write_final(engine, result, run_id)
        else:
            result = build_result(engine, run_id=run_id)
            result["meta"]["all_completed"] = False

        output_paths = None
        if out_dir is not None:
            output_paths = write_result_files(result, out_dir)

        return {
            "engine": engine,
            "result": result,
            "db_path": str(db_path),
            "run_id": run_id,
            "table_counts": store.table_counts(),
            "output_paths": {key: str(path) for key, path in output_paths.items()} if output_paths else {},
        }
    finally:
        store.close()


def resume_with_sqlite(
    db_path: Path | str,
    out_dir: Path | str | None = None,
    max_rounds: int | None = None,
) -> dict[str, Any]:
    store = SchedulerStore(db_path)
    try:
        run_id, bundle = store.latest_run()
        _, state = store.latest_checkpoint(run_id)
        engine = SchedulerEngine(bundle, state)
        engine.state["run_id"] = run_id

        while not engine.state["finished"]:
            engine.step()
            store.commit_round(engine, run_id)
            if max_rounds is not None and int(engine.state["current_round"]) >= max_rounds:
                break

        if engine.state["finished"]:
            result = build_result(engine, run_id=run_id)
            store.write_final(engine, result, run_id)
        else:
            result = build_result(engine, run_id=run_id)
            result["meta"]["all_completed"] = False

        output_paths = None
        if out_dir is not None:
            output_paths = write_result_files(result, out_dir)

        return {
            "engine": engine,
            "result": result,
            "db_path": str(db_path),
            "run_id": run_id,
            "table_counts": store.table_counts(),
            "output_paths": {key: str(path) for key, path in output_paths.items()} if output_paths else {},
        }
    finally:
        store.close()
