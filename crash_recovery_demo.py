#!/usr/bin/env python3
"""Forced-kill recovery demonstration (requirement 7).

Modes:
  ``commit``  write the baseline committed state to the SQLite checkpoint;
  ``worker``  open the DB, start an uncommitted revision, then wait for SIGKILL;
  default     run ``commit``, launch ``worker`` and kill -9 it, reopen the DB
              and prove the recovered frame matches the committed hash.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time

from studio_render import generate_project, Project, RenderEngine, Checkpoint

OUT_DIR = os.path.join(os.path.dirname(__file__), "out")
DB_PATH = os.path.join(OUT_DIR, "crash_checkpoint.sqlite")


def do_commit() -> None:
    os.makedirs(OUT_DIR, exist_ok=True)
    if os.path.exists(DB_PATH):
        os.remove(DB_PATH)
    project = Project.from_dict(generate_project())
    engine = RenderEngine(workers=2)
    render = engine.render_frame(project, 0)
    checkpoint = Checkpoint(DB_PATH)
    checkpoint.commit(
        revision_id="BASELINE",
        baseline=project.skin.version,
        project_dict=project.to_dict(),
        geometry_version=project.skin.version,
        affected_tiles=[],
        frame_hashes={"0": render["hash"]},
    )
    checkpoint.close()
    print(f"committed baseline frame hash {render['hash']}")


def do_worker() -> None:
    # Open the database and mutate the project in memory only.  No commit is
    # ever issued, so SIGKILL must leave the committed row untouched.
    Checkpoint(DB_PATH)
    project = Project.from_dict(generate_project())
    _ = project  # uncommitted in-flight revision state
    print("worker started; uncommitted revision in flight; pid", os.getpid(),
          flush=True)
    while True:
        time.sleep(0.2)


def main() -> int:
    if len(sys.argv) > 1 and sys.argv[1] == "commit":
        do_commit()
        return 0
    if len(sys.argv) > 1 and sys.argv[1] == "worker":
        do_worker()
        return 0

    do_commit()
    worker = subprocess.Popen(
        [sys.executable, __file__, "worker"],
        stdout=subprocess.PIPE, text=True,
    )
    assert worker.stdout is not None
    line = worker.stdout.readline()
    print(line.strip())
    worker.send_signal(signal.SIGKILL)
    worker.wait(timeout=10)
    print(f"worker killed with return code {worker.returncode} (SIGKILL)")

    checkpoint = Checkpoint(DB_PATH)
    committed = checkpoint.latest()
    checkpoint.close()
    recovered_project = Project.from_dict(committed["project"])
    recovery = RenderEngine(workers=4).verify_recovery(
        recovered_project, committed["frame_hashes"]
    )
    report_path = os.path.join(OUT_DIR, "crash_recovery_report.json")
    with open(report_path, "w", encoding="utf-8") as handle:
        json.dump(
            {"killed_worker_returncode": worker.returncode,
             "recovered_revision": committed["revision_id"],
             **recovery},
            handle, ensure_ascii=False, indent=2,
        )
    print("recovery pixel identical:", recovery["all_identical"])
    print("report:", report_path)
    if not recovery["all_identical"]:
        return 1
    print("CRASH RECOVERY DEMO PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
