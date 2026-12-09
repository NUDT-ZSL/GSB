#!/usr/bin/env python3
"""Fast contract tests for the C++ kernel and independent reference."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from validate import compare_decisions_files, validate_run

BINARY = ROOT / "build" / "wasteassign"
GENERATOR = ROOT / "tools" / "generate_corpus.py"
REFERENCE = ROOT / "tools" / "reference.py"


def run(command: list[str], check: bool = True) -> subprocess.CompletedProcess:
    result = subprocess.run(command, text=True, capture_output=True, check=False)
    if check and result.returncode != 0:
        raise AssertionError(
            "command failed: " + " ".join(command) + "\nstdout:\n" + result.stdout + "\nstderr:\n" + result.stderr
        )
    return result


def generate(root: Path, profile: str, events: int | None = None, boundary_ratio: float | None = None) -> None:
    command = [
        sys.executable,
        str(GENERATOR),
        "--out",
        str(root),
        "--profile",
        profile,
    ]
    if events is not None:
        command.extend(["--events", str(events)])
    if boundary_ratio is not None:
        command.extend(["--boundary-ratio", str(boundary_ratio)])
    run(command)


def reference(root: Path, output: Path) -> None:
    run([sys.executable, str(REFERENCE), "--manifest", str(root / "manifest.json"), "--out", str(output)])


def kernel(root: Path, output: Path, extra: list[str] | None = None, mode: str = "fast") -> None:
    command = [
        str(BINARY),
        "process-manifest",
        "--manifest",
        str(root / "manifest.json"),
        "--out-dir",
        str(output),
        "--mode",
        mode,
    ]
    if extra:
        command.extend(extra)
    run(command)


def validate(root: Path) -> dict:
    return validate_run(root / "manifest.json", root / "kernel", root / "reference")


def read_manifest(root: Path) -> dict:
    return json.loads((root / "manifest.json").read_text(encoding="utf-8"))


def read_events(root: Path) -> list[dict]:
    manifest = read_manifest(root)
    rows = []
    for batch in manifest["batches"]:
        for line in (root / batch["path"]).read_text(encoding="utf-8").splitlines():
            if line.strip():
                rows.append(json.loads(line))
    return rows


def write_variant(root: Path, geometry: str, events: list[dict], sizes: list[int]) -> None:
    root.mkdir(parents=True, exist_ok=True)
    (root / "batches").mkdir(exist_ok=True)
    batches = []
    cursor = 0
    for index, requested in enumerate(sizes):
        size = min(requested, len(events) - cursor)
        if size <= 0:
            continue
        rel = f"batches/B{index:05d}.jsonl"
        with (root / rel).open("w", encoding="utf-8", newline="\n") as handle:
            for event in events[cursor : cursor + size]:
                handle.write(json.dumps(event, ensure_ascii=False, separators=(",", ":")) + "\n")
        batches.append({"batch_id": f"B{index:05d}", "path": rel, "event_count": size})
        cursor += size
    if cursor < len(events):
        rel = "batches/B99999.jsonl"
        with (root / rel).open("w", encoding="utf-8", newline="\n") as handle:
            for event in events[cursor:]:
                handle.write(json.dumps(event, ensure_ascii=False, separators=(",", ":")) + "\n")
        batches.append({"batch_id": "B99999", "path": rel, "event_count": len(events) - cursor})
    manifest = {
        "schema": "waste-manifest-v1",
        "profile": "test-variant",
        "geometry": geometry,
        "event_count": len(events),
        "batches": batches,
    }
    (root / "manifest.json").write_text(json.dumps(manifest, separators=(",", ":")) + "\n", encoding="utf-8")


def test_grid_reference_and_accounts() -> None:
    with tempfile.TemporaryDirectory(prefix="waste-contract-grid-") as temp:
        root = Path(temp)
        generate(root, "base", events=1000)
        reference(root, root / "reference")
        kernel(root, root / "kernel")
        report = validate(root)
        assert report["difference_count"] == 0
        assert report["kernel_event_count"] == 1000
        assert report["summary_difference_count"] == 0
        assert report["missing_evidence_count"] == 0
        assert report["orphan_evidence_count"] == 0


def test_boundary_stress_and_edge_profiles() -> None:
    with tempfile.TemporaryDirectory(prefix="waste-contract-edge-") as temp:
        base = Path(temp)
        cases = [
            ("boundary25", 1200, 0.40),
            ("triangle", None, None),
            ("nearhole", None, None),
            ("empty", None, None),
            ("single", None, None),
            ("samepoint", 120, None),
        ]
        reports = {}
        for profile, events, ratio in cases:
            root = base / profile
            generate(root, profile, events=events, boundary_ratio=ratio)
            reference(root, root / "reference")
            kernel(root, root / "kernel")
            reports[profile] = validate(root)
            assert reports[profile]["difference_count"] == 0, profile
            assert reports[profile]["boundary_without_ownership_count"] == 0
            assert reports[profile]["boundary_ambiguous_count"] == 0
        assert reports["boundary25"]["boundary_ratio"] >= 0.25
        assert reports["nearhole"]["kernel_event_count"] > 0
        rows = [
            json.loads(line)
            for line in (base / "nearhole" / "kernel" / "decisions.jsonl").read_text().splitlines()
            if line.strip()
        ]
        assert all(not row["assigned"] for row in rows if row["evidence_category"] == "inside_hole")


def test_split_order_and_reuse_invalidation() -> None:
    with tempfile.TemporaryDirectory(prefix="waste-contract-reuse-") as temp:
        base = Path(temp)
        generate(base, "base", events=600)
        reference(base, base / "reference")
        state = base / "state.json"
        kernel(base, base / "kernel", ["--state-out", str(state)])
        base_report = validate(base)
        assert base_report["difference_count"] == 0
        events = read_events(base)
        shuffled = [events[(index * 389 + 17) % len(events)] for index in range(len(events))]
        split = base / "split"
        write_variant(split, "../geometry.json", shuffled, [1, 7, 31, 97, 464])
        kernel(
            split,
            split / "kernel",
            ["--state-in", str(state), "--state-out", str(split / "state.json")],
        )
        diffs, count = compare_decisions_files(
            split / "kernel" / "decisions.jsonl", base / "kernel" / "decisions.jsonl"
        )
        assert count == 0, diffs[:2]
        for name in ("region_summary.json", "area_summary.json", "unassigned_summary.json"):
            assert json.loads((split / "kernel" / name).read_text()) == json.loads(
                (base / "kernel" / name).read_text()
            )
        split_metrics = json.loads((split / "kernel" / "metrics.json").read_text())
        assert not split_metrics["state_invalidated"]
        assert split_metrics["state_hit_count"] >= len(events)

        mutated = base / "mutated"
        geometry = json.loads((base / "geometry.json").read_text())
        for area in geometry["areas"]:
            if area["area_id"] == "A00000":
                area["outer"][1][0] = 200
                area["outer"][2][0] = 200
                break
        mutated.mkdir()
        (mutated / "geometry.json").write_text(json.dumps(geometry) + "\n", encoding="utf-8")
        write_variant(mutated, "geometry.json", events, [113, 487])
        reference(mutated, mutated / "reference")
        kernel(mutated, mutated / "full")
        kernel(
            mutated,
            mutated / "reuse",
            ["--state-in", str(state), "--state-out", str(mutated / "state.json")],
        )
        diffs, count = compare_decisions_files(
            mutated / "reuse" / "decisions.jsonl", mutated / "full" / "decisions.jsonl"
        )
        assert count == 0, diffs[:2]
        report = validate_run(mutated / "manifest.json", mutated / "full", mutated / "reference")
        assert report["difference_count"] == 0
        metrics = json.loads((mutated / "reuse" / "metrics.json").read_text())
        assert metrics["state_invalidated"]


def test_generator_repeatability() -> None:
    with tempfile.TemporaryDirectory(prefix="waste-contract-repeat-") as temp:
        base = Path(temp)
        first = base / "first"
        second = base / "second"
        generate(first, "base", events=300)
        generate(second, "base", events=300)
        for relative in ["geometry.json", "manifest.json", "config.json"] + [
            f"batches/B{index:05d}.jsonl" for index in range(1)
        ]:
            assert (first / relative).read_bytes() == (second / relative).read_bytes(), relative


def main() -> int:
    if not BINARY.exists():
        raise SystemExit("build/wasteassign missing; run ./build.sh")
    tests = [
        test_grid_reference_and_accounts,
        test_boundary_stress_and_edge_profiles,
        test_split_order_and_reuse_invalidation,
        test_generator_repeatability,
    ]
    for test in tests:
        test()
        print("PASS", test.__name__)
    print(json.dumps({"status": "ok", "tests": len(tests)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
