from __future__ import annotations

import random
import shutil
from pathlib import Path
from typing import Any

from .model import LayerSpec
from .topology import build_topology, transitive_dependents
from .utils import dump_json, sha256_bytes


DEFAULT_SEED = 20261206
DEFAULT_LAYER_COUNT = 36
TARGET_VERSION = "v2026.12.01"
TARGET_SEQUENCE = 4
CANDIDATE_VERSION = "v2026.11.10"
CANDIDATE_SEQUENCE = 2
INCOMPLETE_VERSION = "v2026.11.25"
INCOMPLETE_SEQUENCE = 3
OLD_VERSION = "v2026.10.20"
OLD_SEQUENCE = 1

DUMMY_FINGERPRINT = "sha256:" + "0" * 64


def layer_id(index: int, layer_count: int) -> str:
    width = max(3, len(str(layer_count)))
    return f"L{index + 1:0{width}d}"


def deterministic_content(seed: int, version_sequence: int, index: int, length: int, variant: bool) -> bytes:
    content_key = f"stable-{index}" if not variant else f"variant-seq-{version_sequence}-index-{index}"
    rng = random.Random(f"{seed}|{content_key}")
    return rng.randbytes(length)


def generate_dependency_indices(layer_count: int, seed: int) -> list[list[int]]:
    dependencies: list[list[int]] = []
    for index in range(layer_count):
        if index == 0:
            dependencies.append([])
            continue
        current: set[int] = set()
        stage = index // 6
        track = index % 6
        if stage > 0:
            previous_stage_start = (stage - 1) * 6
            previous_stage_count = min(6, layer_count - previous_stage_start)
            current.add(previous_stage_start + min(track, previous_stage_count - 1))
            current.add(previous_stage_start + (track + 1) % previous_stage_count)
            if (index + seed) % 3 == 0:
                current.add(previous_stage_start + (track + 3) % previous_stage_count)
        current.add(0)
        current.discard(index)
        dependencies.append(sorted(current))
    return dependencies


def _incomparable(topology: Any, index_a: int, index_b: int, layer_count: int) -> bool:
    id_a = layer_id(index_a, layer_count)
    id_b = layer_id(index_b, layer_count)
    return id_b not in transitive_dependents(id_a, topology.dependents) and (
        id_a not in transitive_dependents(id_b, topology.dependents)
    )


def _choose_pair(
    topology: Any,
    layer_count: int,
    preferred_pairs: list[tuple[int, int]],
) -> tuple[int, int]:
    for first, second in preferred_pairs:
        if 0 <= first < layer_count and 0 <= second < layer_count:
            if _incomparable(topology, first, second, layer_count):
                return first, second
    for first in range(layer_count):
        for second in range(first + 1, layer_count):
            if _incomparable(topology, first, second, layer_count):
                return first, second
    raise RuntimeError("无法选择两个互不构成依赖闭包的故障层")


def _write_cache_terminal(
    terminal_dir: Path,
    *,
    terminal_id: str,
    terminal_name: str,
    layer_count: int,
    lengths: list[int],
    target_contents: list[bytes],
    target_fingerprints: list[str],
    dependency_indices: list[list[int]],
    corrupt_indices: set[int],
    gap_indices: set[int],
    candidate: dict[str, Any] | None = None,
) -> Path:
    blob_dir = terminal_dir / "blobs"
    blob_dir.mkdir(parents=True, exist_ok=True)
    entries: list[dict[str, Any]] = []

    for index in range(layer_count):
        lid = layer_id(index, layer_count)
        if index in gap_indices:
            continue
        content = target_contents[index]
        fingerprint = target_fingerprints[index]
        if index in corrupt_indices:
            mutated = bytearray(content)
            mutation_position = len(mutated) // 2
            mutated[mutation_position] ^= 0xFF
            content = bytes(mutated)
            fingerprint = sha256_bytes(content)
        relative_path = f"blobs/{lid}.target.bin"
        (terminal_dir / relative_path).write_bytes(content)
        entries.append(
            {
                "layer_id": lid,
                "length": len(content),
                "fingerprint": fingerprint,
                "path": relative_path,
                "source_version": TARGET_VERSION,
            }
        )

    if candidate is not None:
        candidate_version = candidate["version"]
        candidate_sequence = candidate["sequence"]
        candidate_fingerprints = candidate["fingerprints"]
        variant_indices = candidate["variant_indices"]
        for index in range(layer_count):
            lid = layer_id(index, layer_count)
            candidate_fp = candidate_fingerprints[index]
            if candidate_fp == target_fingerprints[index]:
                entries.append(
                    {
                        "layer_id": lid,
                        "length": lengths[index],
                        "fingerprint": candidate_fp,
                        "path": f"blobs/{lid}.target.bin",
                        "source_version": candidate_version,
                    }
                )
                continue
            content = deterministic_content(
                candidate["seed"], candidate_sequence, index, lengths[index], index in variant_indices
            )
            relative_path = f"blobs/{lid}.{candidate_version}.bin"
            (terminal_dir / relative_path).write_bytes(content)
            entries.append(
                {
                    "layer_id": lid,
                    "length": len(content),
                    "fingerprint": sha256_bytes(content),
                    "path": relative_path,
                    "source_version": candidate_version,
                }
            )

    cache_state = {
        "cache_format": "layer-cache-state-v1",
        "terminal_id": terminal_id,
        "terminal_name": terminal_name,
        "cache_root": "blobs",
        "entries": entries,
    }
    cache_path = terminal_dir / "cache_state.json"
    dump_json(cache_path, cache_state)
    return cache_path


def generate_sample(
    output_dir: str | Path,
    *,
    seed: int = DEFAULT_SEED,
    layer_count: int = DEFAULT_LAYER_COUNT,
) -> dict[str, Any]:
    if layer_count < 12:
        raise ValueError("样本层数至少为 12，以覆盖拓扑依赖与闭包场景")
    output_root = Path(output_dir)
    shutil.rmtree(output_root, ignore_errors=True)
    output_root.mkdir(parents=True, exist_ok=True)

    length_rng = random.Random(seed ^ 0x1234)
    lengths = [512 + length_rng.randrange(0, 2048) for _ in range(layer_count)]
    dependency_indices = generate_dependency_indices(layer_count, seed)
    dummy_layers = [
        LayerSpec(
            layer_id=layer_id(index, layer_count),
            length=lengths[index],
            fingerprint=DUMMY_FINGERPRINT,
            depends_on=tuple(layer_id(dep, layer_count) for dep in dependency_indices[index]),
            manifest_index=index,
        )
        for index in range(layer_count)
    ]
    topology = build_topology(dummy_layers)
    if not topology.valid:
        raise RuntimeError("生成器构造的样本拓扑不应包含环或悬空依赖")

    corrupt_index = 18 if layer_count > 18 else layer_count // 2
    variant_indices = {
        corrupt_index,
        min(layer_count - 1, corrupt_index + 10),
        min(layer_count - 1, corrupt_index + 15),
    }
    variant_indices.discard(0)
    while len(variant_indices) < min(3, layer_count):
        variant_indices.add(len(variant_indices) + 1)

    multi_gap_pair = _choose_pair(
        topology,
        layer_count,
        [
            (10, 11),
            (10, 12),
            (13, 14),
            (20, 21),
        ],
    )
    one_gap_index = 22 if layer_count > 22 else layer_count - 2
    mixed_corrupt_index, mixed_gap_index = _choose_pair(
        topology,
        layer_count,
        [
            (15, 13),
            (16, 14),
            (21, 19),
            (27, 25),
        ],
    )

    target_contents = [
        deterministic_content(seed, TARGET_SEQUENCE, index, lengths[index], index in variant_indices)
        for index in range(layer_count)
    ]
    target_fingerprints = [sha256_bytes(content) for content in target_contents]

    def version_payload(sequence: int) -> list[dict[str, Any]]:
        return [
            {
                "id": layer_id(index, layer_count),
                "length": lengths[index],
                "fingerprint": sha256_bytes(
                    deterministic_content(
                        seed, sequence, index, lengths[index], index in variant_indices
                    )
                ),
            }
            for index in range(layer_count)
        ]

    candidate_layers = version_payload(CANDIDATE_SEQUENCE)
    oldest_layers = version_payload(OLD_SEQUENCE)
    incomplete_layers = version_payload(INCOMPLETE_SEQUENCE)
    omitted_index = 5 if layer_count > 5 else layer_count - 1
    incomplete_layers = [
        layer for index, layer in enumerate(incomplete_layers) if index != omitted_index
    ]

    manifest_dict = {
        "artifact": "chem-experiment-step-recognition",
        "manifest_format": "layer-manifest-v1",
        "target_version": TARGET_VERSION,
        "version_sequence": TARGET_SEQUENCE,
        "fingerprint_algorithm": "sha256",
        "seed": seed,
        "layers": [
            {
                "id": layer_id(index, layer_count),
                "name": f"实验步骤识别层 {index + 1:03d}",
                "length": lengths[index],
                "fingerprint": target_fingerprints[index],
                "depends_on": [
                    layer_id(dependency, layer_count)
                    for dependency in dependency_indices[index]
                ],
            }
            for index in range(layer_count)
        ],
    }
    dump_json(output_root / "manifest.json", manifest_dict)

    history_dict = {
        "history_format": "layer-version-coverage-v1",
        "versions": [
            {
                "version": INCOMPLETE_VERSION,
                "sequence": INCOMPLETE_SEQUENCE,
                "released_at": "2026-11-25T10:30:00+08:00",
                "complete": False,
                "missing_layer_ids": [layer_id(omitted_index, layer_count)],
                "note": "课堂分发前打包中断，覆盖清单缺少一个层",
                "layers": incomplete_layers,
            },
            {
                "version": CANDIDATE_VERSION,
                "sequence": CANDIDATE_SEQUENCE,
                "released_at": "2026-11-10T09:00:00+08:00",
                "complete": True,
                "layers": candidate_layers,
            },
            {
                "version": OLD_VERSION,
                "sequence": OLD_SEQUENCE,
                "released_at": "2026-10-20T09:00:00+08:00",
                "complete": True,
                "layers": oldest_layers,
            },
        ],
    }
    dump_json(output_root / "history.json", history_dict)
    dump_json(
        output_root / "classroom_event.json",
        {
            "event_id": "CLASS-20261206-AM",
            "event_type": "pre_class_distribution",
            "class_name": "高二(3)班",
            "expected_version": TARGET_VERSION,
            "expected_sequence": TARGET_SEQUENCE,
            "distribute_before": "2026-12-06T08:00:00+08:00",
        },
    )

    terminals_root = output_root / "terminals"
    terminal_plans = [
        {
            "terminal_id": "T00_READY",
            "terminal_name": "终端00-全量缓存正常",
            "corrupt": set(),
            "gaps": set(),
            "candidate": None,
            "expected_verdict": "可装载",
            "expected_rollback_version": None,
            "expected_rollback_reason": None,
        },
        {
            "terminal_id": "T01_SILENT_CORRUPT",
            "terminal_name": "终端01-单层静默损坏且有旧版缓存",
            "corrupt": {corrupt_index},
            "gaps": set(),
            "candidate": {
                "version": CANDIDATE_VERSION,
                "sequence": CANDIDATE_SEQUENCE,
                "seed": seed,
                "fingerprints": [layer["fingerprint"] for layer in candidate_layers],
                "variant_indices": variant_indices,
            },
            "expected_verdict": "需回退",
            "expected_rollback_version": CANDIDATE_VERSION,
            "expected_rollback_reason": None,
        },
        {
            "terminal_id": "T02_MULTI_GAP",
            "terminal_name": "终端02-多个依赖层缓存缺口",
            "corrupt": set(),
            "gaps": set(multi_gap_pair),
            "candidate": None,
            "expected_verdict": "需补取",
            "expected_rollback_version": None,
            "expected_rollback_reason": "RB_DEPENDENCY_UNSATISFIABLE",
        },
        {
            "terminal_id": "T03_ONE_GAP",
            "terminal_name": "终端03-仅需补取一层",
            "corrupt": set(),
            "gaps": {one_gap_index},
            "candidate": None,
            "expected_verdict": "需补取",
            "expected_rollback_version": None,
            "expected_rollback_reason": "RB_DEPENDENCY_UNSATISFIABLE",
        },
        {
            "terminal_id": "T04_MIXED_NO_ROLLBACK",
            "terminal_name": "终端04-损坏与缺口并存且无回退候选",
            "corrupt": {mixed_corrupt_index},
            "gaps": {mixed_gap_index},
            "candidate": None,
            "expected_verdict": "需补取",
            "expected_rollback_version": None,
            "expected_rollback_reason": "RB_DEPENDENCY_UNSATISFIABLE",
        },
    ]

    truth_terminals: dict[str, Any] = {}
    for plan in terminal_plans:
        terminal_dir = terminals_root / plan["terminal_id"]
        _write_cache_terminal(
            terminal_dir,
            terminal_id=plan["terminal_id"],
            terminal_name=plan["terminal_name"],
            layer_count=layer_count,
            lengths=lengths,
            target_contents=target_contents,
            target_fingerprints=target_fingerprints,
            dependency_indices=dependency_indices,
            corrupt_indices=plan["corrupt"],
            gap_indices=plan["gaps"],
            candidate=plan["candidate"],
        )
        fault_entries = []
        for index in sorted(plan["corrupt"] | plan["gaps"]):
            kind = (
                "SILENT_CORRUPTION"
                if index in plan["corrupt"]
                else "CACHE_GAP"
            )
            fault_entries.append(
                {"index": index, "layer_id": layer_id(index, layer_count), "failure_type": kind}
            )
        fault_ids = [item["layer_id"] for item in fault_entries]
        ordered_fault_ids = sorted(fault_ids, key=lambda lid: topology.position[lid])
        truth_terminals[plan["terminal_id"]] = {
            "terminal_name": plan["terminal_name"],
            "faults": fault_entries,
            "expected_diagnostic_layer_ids_in_topo_order": ordered_fault_ids,
            "expected_first_failure_layer_id": ordered_fault_ids[0] if ordered_fault_ids else None,
            "expected_first_failure_position": (
                topology.position[ordered_fault_ids[0]] if ordered_fault_ids else None
            ),
            "expected_verdict": plan["expected_verdict"],
            "expected_rollback_version": plan["expected_rollback_version"],
            "expected_rollback_reason_code": plan["expected_rollback_reason"],
        }

    edge_dir = output_root / "edge_cases"
    good_fp = sha256_bytes(b"edge-case-fingerprint-truth")
    invalid_manifest = {
        "artifact": "edge-invalid",
        "target_version": "edge-invalid-v1",
        "version_sequence": 1,
        "fingerprint_algorithm": "sha256",
        "layers": [
            {
                "id": "E001",
                "length": 128,
                "fingerprint": good_fp,
                "depends_on": [],
            },
            {
                "id": "E002_MISSING_FP",
                "length": 256,
                "depends_on": ["E001"],
            },
            {
                "id": "E003_BAD_LENGTH",
                "length": 0,
                "fingerprint": good_fp,
                "depends_on": ["E001"],
            },
            {
                "id": "E004_BAD_FP",
                "length": 512,
                "fingerprint": "sha256:not-a-valid-digest",
                "depends_on": ["E002_MISSING_FP"],
            },
        ],
    }
    dump_json(edge_dir / "invalid_manifest.json", invalid_manifest)

    broken_manifest = {
        "artifact": "edge-broken-dependency",
        "target_version": "edge-broken-v1",
        "version_sequence": 1,
        "fingerprint_algorithm": "sha256",
        "layers": [
            {"id": "D1", "length": 64, "fingerprint": good_fp, "depends_on": ["D3"]},
            {"id": "D2", "length": 64, "fingerprint": good_fp, "depends_on": ["D1"]},
            {
                "id": "D3",
                "length": 64,
                "fingerprint": good_fp,
                "depends_on": ["D2", "DANGLING_X"],
            },
        ],
    }
    dump_json(edge_dir / "dep_broken_manifest.json", broken_manifest)
    dump_json(edge_dir / "history_only_incomplete.json", {"versions": [history_dict["versions"][0]]})

    truth = {
        "seed": seed,
        "layer_count": layer_count,
        "fingerprint_algorithm": "sha256",
        "target_version": TARGET_VERSION,
        "candidate_version": CANDIDATE_VERSION,
        "files": {
            "manifest": "manifest.json",
            "history": "history.json",
            "event": "classroom_event.json",
            "terminals": "terminals",
            "edge_cases": "edge_cases",
        },
        "embedded_fingerprint_truth": {
            "target_version": TARGET_VERSION,
            "layers": [
                {
                    "layer_id": layer_id(index, layer_count),
                    "length": lengths[index],
                    "fingerprint": target_fingerprints[index],
                }
                for index in range(layer_count)
            ],
        },
        "dependency_order": topology.order,
        "terminals": truth_terminals,
    }
    dump_json(output_root / "sample_truth.json", truth)
    return {"output_dir": output_root, "truth": truth, "manifest": manifest_dict, "history": history_dict}


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="生成固定种子的分层校验样本")
    default_output = Path(__file__).resolve().parents[1] / "generated_data" / f"seed-{DEFAULT_SEED}"
    parser.add_argument("--output", type=Path, default=default_output)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--layers", type=int, default=DEFAULT_LAYER_COUNT)
    args = parser.parse_args(argv)
    bundle = generate_sample(args.output, seed=args.seed, layer_count=args.layers)
    truth = bundle["truth"]
    print(f"样本已生成: {args.output}")
    print(f"固定种子: {args.seed}; 层数: {args.layers}; 终端数: {len(truth['terminals'])}")
    for terminal_id, expected in truth["terminals"].items():
        print(
            f"  - {terminal_id}: 首失败={expected['expected_first_failure_layer_id']} "
            f"位置={expected['expected_first_failure_position']} "
            f"裁决={expected['expected_verdict']} "
            f"回退={expected['expected_rollback_version'] or expected['expected_rollback_reason_code'] or '-'}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
