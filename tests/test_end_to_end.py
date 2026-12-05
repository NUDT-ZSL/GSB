from __future__ import annotations

import hashlib
import json
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from station_volume.format import HEADER_SIZE


ROOT = Path(__file__).resolve().parents[1]
SAMPLE_FILES = (
    "config.json",
    "manifest.json",
    "volume-healthy.img",
    "volume-damaged.img",
)


def run_cli(*args: str, check: bool = True, timeout: float = 30.0) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        [sys.executable, "-m", "station_volume", *args],
        cwd=ROOT,
        text=True,
        capture_output=True,
        timeout=timeout,
    )
    if check and result.returncode != 0:
        raise AssertionError(
            f"command failed: {result.args}\nstdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )
    return result


def generate(work_dir: Path, seed: int = 20261206) -> None:
    run_cli(
        "generate",
        "--work-dir",
        str(work_dir),
        "--seed",
        str(seed),
    )


def analyze(work_dir: Path, *extra: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return run_cli(
        "analyze",
        "--work-dir",
        str(work_dir),
        *extra,
        check=check,
    )


def file_digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


class StationVolumeEndToEndTest(unittest.TestCase):
    def test_sample_generation_is_byte_deterministic(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            first = root / "first"
            second = root / "second"
            generate(first)
            generate(second)
            for name in SAMPLE_FILES:
                self.assertEqual(
                    file_digest(first / "sample" / name),
                    file_digest(second / "sample" / name),
                    name,
                )

    def test_parity_block_can_sit_inside_the_stripe(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            work = Path(temporary) / "run"
            run_cli(
                "generate",
                "--work-dir",
                str(work),
                "--parity-position",
                "1",
            )
            analyze(work)
            state = load_json(work / "state.json")
            self.assertEqual(state["config"]["parity_position"], 1)
            self.assertEqual(state["stats"]["rebuilt_block_count"], 3)
            self.assertEqual(
                state["read_verification"]["successful_content_mismatch_count"],
                0,
            )
            self.assertTrue(state["read_verification"]["mapping_boundary_checks_ok"])

    def test_analysis_rebuilds_and_verifies_against_healthy_baseline(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            work = Path(temporary) / "run"
            generate(work)
            analyze(work)
            state = load_json(work / "state.json")
            manifest = load_json(work / "sample" / "manifest.json")
            healthy = (work / "sample" / "volume-healthy.img").read_bytes()
            expected = manifest["expected_results"]

            self.assertEqual(state["progress"]["status"], "complete")
            self.assertEqual(
                state["incomplete_write_stripes"],
                expected["incomplete_write_stripes"],
            )
            actual_silent = [
                [block["stripe_no"], block["block_no"]]
                for block in state["blocks"]
                if block["silently_damaged"]
            ]
            expected_silent = [
                [item["stripe_no"], item["block_no"]]
                for item in expected["silent_damage_blocks"]
            ]
            self.assertEqual(actual_silent, expected_silent)
            actual_layout = [
                [block["stripe_no"], block["block_no"]]
                for block in state["blocks"]
                if block["status"] == "layout_invalid"
            ]
            expected_layout = [
                [item["stripe_no"], item["block_no"]]
                for item in expected["layout_invalid_blocks"]
            ]
            self.assertEqual(actual_layout, expected_layout)

            rebuilt_keys = [
                [entry["stripe_no"], entry["block_no"]]
                for entry in state["rebuilt_blocks"]
            ]
            expected_keys = [
                [item["stripe_no"], item["block_no"]]
                for item in expected["rebuilt_blocks"]
            ]
            self.assertEqual(rebuilt_keys, expected_keys)
            self.assertEqual(
                [stripe["stripe_no"] for stripe in state["stripes"] if stripe["recovery_status"] == "repairable"],
                expected["recoverable_stripes"],
            )
            self.assertEqual(
                [
                    stripe["stripe_no"]
                    for stripe in state["stripes"]
                    if stripe["recovery_status"] == "unrecoverable"
                ],
                expected["unrecoverable_stripes"],
            )

            for entry in state["rebuilt_blocks"]:
                rebuilt = (work / entry["body_file"]).read_bytes()
                config = manifest["config"]
                offset = (
                    (
                        entry["stripe_no"] * config["stripe_width"]
                        + entry["block_no"]
                    )
                    * config["block_stride"]
                    + HEADER_SIZE
                )
                expected_body = healthy[offset : offset + config["body_length"]]
                self.assertEqual(rebuilt, expected_body, entry["body_file"])
                self.assertEqual(entry["rebuilt_body_digest"], entry["registered_digest"])

            evidence = expected["silent_damage_blocks"]
            for item in evidence:
                if item["reason"] == "body_digest_mismatch_in_incomplete_stripe":
                    block = next(
                        block
                        for block in state["blocks"]
                        if block["stripe_no"] == item["stripe_no"]
                        and block["block_no"] == item["block_no"]
                    )
                    self.assertTrue(block["damage_in_incomplete_stripe"])

            for stripe_no in expected["unrecoverable_stripes"]:
                for rebuilt in state["rebuilt_blocks"]:
                    self.assertNotEqual(rebuilt["stripe_no"], stripe_no)

            stats = state["stats"]
            self.assertEqual(
                stats["rebuilt_block_count"],
                len(state["rebuilt_blocks"]),
            )
            self.assertEqual(
                stats["successful_rebuild_count"],
                len(state["rebuilt_blocks"]),
            )
            self.assertEqual(
                stats["rebuild_attempt_count"],
                stats["successful_rebuild_count"] + stats["failed_rebuild_count"],
            )
            self.assertEqual(
                stats["damage_list_count"],
                stats["silent_corruption_block_count"]
                + stats["layout_invalid_block_count"],
            )

            verification = state["read_verification"]
            self.assertEqual(verification["request_count"], len(manifest["read_requests"]))
            self.assertEqual(verification["successful_content_mismatch_count"], 0)
            self.assertEqual(verification["successful_key_mismatch_count"], 0)
            self.assertEqual(verification["unexpected_degraded_failure_count"], 0)
            self.assertGreater(verification["expected_degraded_failure_count"], 0)
            self.assertTrue(verification["mapping_boundary_checks_ok"])
            self.assertTrue(
                verification["read_content_unchanged_for_all_served_records"]
            )
            self.assertGreater(stats["read_rebuilt_count"], 0)
            self.assertGreater(stats["read_original_count"], 0)

    def test_deterministic_interruption_resume_equals_full_run(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            full = root / "full"
            resumed = root / "resumed"
            generate(full)
            generate(resumed)
            analyze(full)

            interrupted = analyze(
                resumed,
                "--interrupt-after-rebuilds",
                "1",
                check=False,
            )
            self.assertEqual(interrupted.returncode, 130)
            partial = load_json(resumed / "state.json")
            self.assertEqual(partial["progress"]["status"], "in_progress")
            self.assertEqual(len(partial["rebuilt_blocks"]), 1)
            analyze(resumed)

            self.assertEqual(
                file_digest(full / "state.json"),
                file_digest(resumed / "state.json"),
            )
            for report in sorted((full / "reports").iterdir()):
                self.assertEqual(
                    file_digest(report),
                    file_digest(resumed / "reports" / report.name),
                    report.name,
                )
            for rebuilt in sorted((full / "rebuilt").iterdir()):
                self.assertEqual(
                    file_digest(rebuilt),
                    file_digest(resumed / "rebuilt" / rebuilt.name),
                    rebuilt.name,
                )

    def test_state_fingerprint_mismatch_discards_old_rebuilds(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            work = Path(temporary) / "run"
            generate(work)
            analyze(work)
            before = load_json(work / "state.json")
            damaged_path = work / "sample" / "volume-damaged.img"
            damaged = bytearray(damaged_path.read_bytes())
            target = next(
                entry
                for entry in before["rebuilt_blocks"]
                if entry["stripe_no"] == 1
            )
            config = before["config"]
            block_offset = (
                (
                    target["stripe_no"] * config["stripe_width"]
                    + target["block_no"]
                )
                * config["block_stride"]
                + HEADER_SIZE
            )
            damaged[block_offset + 200] ^= 0x5A
            damaged_path.write_bytes(bytes(damaged))
            second = analyze(work)
            after = load_json(work / "state.json")
            self.assertIn("state_mismatch=1", second.stderr)
            self.assertIn("sample_warning=damaged_volume_sha256", second.stderr)
            self.assertIn("new_rebuild_blocks_this_run=3", second.stdout)
            self.assertNotEqual(
                before["image"]["damaged_volume_sha256"],
                after["image"]["damaged_volume_sha256"],
            )
            self.assertEqual(after["progress"]["status"], "complete")
            self.assertEqual(after["stats"]["rebuilt_block_count"], 3)

    def test_real_sigterm_then_resume_equals_full_run(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            full = root / "full"
            signalled = root / "signalled"
            generate(full)
            generate(signalled)
            analyze(full)

            process = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "station_volume",
                    "analyze",
                    "--work-dir",
                    str(signalled),
                    "--delay-after-rebuild-ms",
                    "500",
                ],
                cwd=ROOT,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            deadline = time.monotonic() + 10
            partial_seen = False
            while time.monotonic() < deadline:
                if process.poll() is not None:
                    break
                state_path = signalled / "state.json"
                if state_path.exists():
                    try:
                        current = load_json(state_path)
                    except (OSError, json.JSONDecodeError):
                        current = None
                    if (
                        current
                        and current.get("progress", {}).get("status") == "in_progress"
                        and len(current.get("rebuilt_blocks", [])) >= 1
                    ):
                        partial_seen = True
                        break
                time.sleep(0.02)
            self.assertTrue(partial_seen, "did not observe a resumable partial state")
            process.send_signal(signal.SIGTERM)
            stdout, stderr = process.communicate(timeout=10)
            self.assertEqual(process.returncode, 143, (stdout, stderr))
            partial = load_json(signalled / "state.json")
            self.assertEqual(partial["progress"]["status"], "in_progress")
            analyze(signalled)
            self.assertEqual(
                file_digest(full / "state.json"),
                file_digest(signalled / "state.json"),
            )


if __name__ == "__main__":
    unittest.main()
