from __future__ import annotations

import json
from pathlib import Path

from spectral_orchestrator.generator import GeneratorConfig, generate_inputs
from spectral_orchestrator.inputs import load_and_validate


def test_generator_is_byte_deterministic(tmp_path: Path) -> None:
    config = GeneratorConfig(
        seed=424242,
        member_count=24,
        device_count=6,
        failure_count=4,
        join_count=3,
    )
    first = tmp_path / "first"
    second = tmp_path / "second"
    generate_inputs(first, config)
    generate_inputs(second, config)

    names = sorted(path.name for path in first.iterdir())
    assert names == sorted(path.name for path in second.iterdir())
    for name in names:
        assert (first / name).read_bytes() == (second / name).read_bytes()


def test_generator_produces_validation_cases_and_contiguous_stream(
    generated_inputs: Path,
) -> None:
    inputs, outcome = load_and_validate(generated_inputs)
    codes = {item["business_code"] for item in outcome.rejections}
    assert {2001, 2002, 2003, 2004, 2006}.issubset(codes)
    assert len(outcome.members) == len({member.member_id for member in outcome.members})
    assert len(inputs.sample_stream) > 0
    assert [record["position"] for record in inputs.sample_stream] == list(
        range(len(inputs.sample_stream))
    )
    assert len({record["sample_index"] for record in inputs.sample_stream}) == len(
        inputs.sample_stream
    )


def test_manifest_hashes_every_generated_input(generated_inputs: Path) -> None:
    manifest = json.loads((generated_inputs / "manifest.json").read_text("utf-8"))
    assert manifest["algorithm"] == "sha256"
    assert set(manifest["files"]) == {
        "config.json",
        "devices.json",
        "events.json",
        "members.json",
        "sample_stream.jsonl",
    }

