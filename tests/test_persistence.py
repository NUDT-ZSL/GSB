from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from endpoint_kernel.engine import EndpointKernel
from endpoint_kernel.input import bundle_from_dict
from endpoint_kernel.storage import FileStore


def _persist_bundle() -> dict:
    return {
        "agents": ["agent-a"],
        "initial_endpoints": {"ep-a": False, "ep-b": False},
        "events": [
            {"version": version, "endpoint": "ep-a", "ready": bool(version % 2), "arrival_seq": version}
            for version in range(1, 8)
        ],
        "subscriptions": [
            {"agent_id": "agent-a", "endpoint": "ep-a", "from_version": 1}
        ],
        "snapshots": [
            {
                "agent_id": "agent-a",
                "version": 4,
                "created_clock": 5,
                "endpoints": {"ep-a": False},
            }
        ],
    }


class PersistenceTests(unittest.TestCase):
    def test_restart_restores_committed_views_and_version(self) -> None:
        bundle = bundle_from_dict(_persist_bundle())
        with tempfile.TemporaryDirectory() as directory:
            store = FileStore(directory)
            kernel = EndpointKernel(bundle, store)
            kernel.apply_batch(bundle.events[:5])
            self.assertEqual(kernel.state.commit_seq, 1)
            committed = {
                agent: (view.version, dict(view.endpoints))
                for agent, view in kernel.state.views.items()
            }
            restart = EndpointKernel(bundle, FileStore(directory))
            self.assertTrue(restart.restored)
            self.assertEqual(restart.state.commit_seq, 1)
            self.assertEqual(restart.state.global_version, 5)
            restored = {
                agent: (view.version, dict(view.endpoints))
                for agent, view in restart.state.views.items()
            }
            self.assertEqual(restored, committed)
            replayed = restart.apply_batch(bundle.events[:5])
            self.assertTrue(replayed["ok"], replayed)
            self.assertFalse(replayed["state_mutated"])
            self.assertEqual(restart.state.commit_seq, 1)

    def test_sigkill_during_commit_keeps_previous_image(self) -> None:
        root = Path(__file__).resolve().parents[1]
        bundle_data = _persist_bundle()
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            bundle_path = work / "bundle.json"
            initial_batch = work / "initial.json"
            crash_batch = work / "crash.json"
            state_dir = work / "state"
            bundle_path.write_text(json.dumps(bundle_data), encoding="utf-8")
            initial_batch.write_text(
                json.dumps({"events": bundle_data["events"][:5]}), encoding="utf-8"
            )
            crash_batch.write_text(
                json.dumps({"events": bundle_data["events"][5:]}), encoding="utf-8"
            )

            base_command = [
                sys.executable,
                str(root / "tests" / "crash_worker.py"),
                str(bundle_path),
                str(initial_batch),
                str(state_dir),
            ]
            completed = subprocess.run(
                base_command,
                cwd=str(root),
                check=False,
                capture_output=True,
                text=True,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)

            crash_command = [
                sys.executable,
                str(root / "tests" / "crash_worker.py"),
                str(bundle_path),
                str(crash_batch),
                str(state_dir),
            ]
            environment = dict(os.environ)
            environment["ENDPOINT_KERNEL_FAULT_STAGE"] = "after_temp_write"
            killed = subprocess.run(
                crash_command,
                cwd=str(root),
                check=False,
                capture_output=True,
                text=True,
                env=environment,
            )
            self.assertNotEqual(killed.returncode, 0)

            persisted = FileStore(state_dir).load()
            self.assertIsNotNone(persisted)
            assert persisted is not None
            self.assertEqual(persisted["commit_seq"], 1)
            self.assertEqual(persisted["global_version"], 5)
            self.assertEqual(persisted["views"]["agent-a"]["version"], 5)

            recovered = EndpointKernel(bundle_from_dict(bundle_data), FileStore(state_dir))
            self.assertEqual(recovered.state.commit_seq, 1)
            self.assertEqual(recovered.state.global_version, 5)
            result = recovered.apply_batch(bundle_data["events"][5:])
            self.assertTrue(result["ok"], result)
            self.assertEqual(recovered.state.global_version, 7)
            self.assertEqual(recovered.state.commit_seq, 2)

    def test_snapshot_baseline_survives_restart(self) -> None:
        bundle = bundle_from_dict(_persist_bundle())
        with tempfile.TemporaryDirectory() as directory:
            kernel = EndpointKernel(
                bundle, FileStore(directory), lag_threshold=0
            )
            kernel.apply_batch(bundle.events[:5])
            synced = kernel.sync_agent("agent-a")
            self.assertTrue(synced["ok"], synced)
            baseline = kernel.state.snapshot_baselines["agent-a"]
            self.assertEqual(baseline["source_version"], 4)
            self.assertEqual(baseline["applied_through_version"], 5)

            restart = EndpointKernel(
                bundle, FileStore(directory), lag_threshold=0
            )
            self.assertTrue(restart.restored)
            self.assertEqual(
                restart.state.snapshot_baselines["agent-a"]["source_version"], 4
            )
            self.assertEqual(
                restart.state.snapshot_baselines["agent-a"]["applied_through_version"],
                5,
            )


if __name__ == "__main__":
    unittest.main()
