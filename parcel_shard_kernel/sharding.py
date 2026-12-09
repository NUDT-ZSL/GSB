from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import numpy as np
import torch

from . import SEMANTICS_VERSION, SNAPSHOT_FORMAT_VERSION
from .utils import canonical_json, sha256_file, sha256_text, write_json

DELIVERY_STRATEGIES = ("manifest_delivery", "shuffle")
INTRA_STRATEGIES = ("delivery_forward", "reverse", "sample_id_asc", "barcode_asc", "hash")


def flatten_state_dict(state_dict: dict[str, torch.Tensor]) -> torch.Tensor:
    pieces = []
    for key in state_dict:
        tensor = state_dict[key].detach().cpu()
        if tensor.dtype != torch.float32:
            raise ValueError(f"parameter {key} must be float32, got {tensor.dtype}")
        pieces.append(tensor.reshape(-1).contiguous())
    return torch.cat(pieces)


def parameter_layout(state_dict: dict[str, torch.Tensor]) -> list[dict[str, Any]]:
    layout: list[dict[str, Any]] = []
    offset = 0
    for key, tensor in state_dict.items():
        numel = int(tensor.numel())
        layout.append(
            {
                "key": key,
                "shape": list(tensor.shape),
                "dtype": str(tensor.dtype).replace("torch.", ""),
                "offset": offset,
                "numel": numel,
            }
        )
        offset += numel
    return layout


def build_parameter_shards(
    root: str | Path,
    model_path: str | Path,
    shard_counts: tuple[int, ...] = (1, 2, 4, 8),
) -> dict[int, dict[str, Any]]:
    root = Path(root)
    checkpoint = torch.load(model_path, map_location="cpu", weights_only=True)
    state_dict = checkpoint["state_dict"]
    vector = flatten_state_dict(state_dict)
    layout = parameter_layout(state_dict)
    vector_digest = hashlib.sha256(vector.numpy().tobytes()).hexdigest()

    declarations: dict[int, dict[str, Any]] = {}
    declarations_dir = root / "shard_declarations"
    for shard_count in shard_counts:
        if shard_count < 1:
            raise ValueError("shard_count must be positive")
        shard_dir = root / "parameter_shards" / f"n={shard_count}"
        shard_dir.mkdir(parents=True, exist_ok=True)
        boundaries = np.linspace(0, int(vector.numel()), shard_count + 1, dtype=int)
        coverage: list[dict[str, Any]] = []
        for shard_id in range(shard_count):
            start = int(boundaries[shard_id])
            end = int(boundaries[shard_id + 1])
            if end <= start:
                raise RuntimeError(f"empty parameter shard {shard_id} for n={shard_count}")
            piece = vector[start:end].clone()
            file_name = f"shard_{shard_id:03d}.pt"
            file_path = shard_dir / file_name
            payload = {
                "format_version": SNAPSHOT_FORMAT_VERSION,
                "shard_id": shard_id,
                "shard_count": shard_count,
                "offset": start,
                "length": end - start,
                "parameters": piece,
            }
            torch.save(payload, file_path)
            relative_file = str(file_path.relative_to(root))
            coverage.append(
                {
                    "shard_id": shard_id,
                    "offset": start,
                    "length": end - start,
                    "file": relative_file,
                    "file_sha256": sha256_file(file_path),
                }
            )
        declaration = {
            "declaration_id": f"parameter-shards-n{shard_count}-{SNAPSHOT_FORMAT_VERSION.replace('.', '_')}",
            "format_version": SNAPSHOT_FORMAT_VERSION,
            "semantics_version": SEMANTICS_VERSION,
            "shard_count": shard_count,
            "parameter_vector_numel": int(vector.numel()),
            "parameter_vector_sha256": vector_digest,
            "parameter_layout": layout,
            "coverage": coverage,
            "delivery_strategies": list(DELIVERY_STRATEGIES),
            "intra_strategies": list(INTRA_STRATEGIES),
        }
        write_json(declarations_dir / f"declaration_n{shard_count}.json", declaration)
        declarations[shard_count] = declaration
    return declarations


def load_shard_declaration(root: str | Path, shard_count: int) -> dict[str, Any]:
    path = Path(root) / "shard_declarations" / f"declaration_n{shard_count}.json"
    if not path.exists():
        raise FileNotFoundError(f"missing shard declaration: {path}")
    from .utils import read_json

    declaration = read_json(path)
    if declaration.get("format_version") not in {"1.0"}:
        raise ValueError(f"unsupported shard declaration version: {declaration.get('format_version')}")
    if int(declaration["shard_count"]) != shard_count:
        raise ValueError("declaration shard_count does not match requested count")
    return declaration


def verify_coverage(declaration: dict[str, Any]) -> None:
    coverage = sorted(declaration["coverage"], key=lambda item: int(item["offset"]))
    expected_offset = 0
    for item in coverage:
        if int(item["offset"]) != expected_offset:
            raise ValueError(
                f"parameter coverage gap/overlap at shard {item['shard_id']}: "
                f"expected offset {expected_offset}, got {item['offset']}"
            )
        expected_offset += int(item["length"])
    if expected_offset != int(declaration["parameter_vector_numel"]):
        raise ValueError("parameter coverage does not cover complete parameter vector")
    if len(coverage) != int(declaration["shard_count"]):
        raise ValueError("coverage entries do not match shard count")


def reassemble_state_dict(root: str | Path, declaration: dict[str, Any]) -> dict[str, torch.Tensor]:
    root = Path(root)
    verify_coverage(declaration)
    pieces: list[torch.Tensor] = []
    for coverage_item in sorted(declaration["coverage"], key=lambda item: int(item["offset"])):
        file_path = root / coverage_item["file"]
        if sha256_file(file_path) != coverage_item["file_sha256"]:
            raise ValueError(f"parameter shard checksum mismatch: {file_path}")
        payload = torch.load(file_path, map_location="cpu", weights_only=True)
        if int(payload["shard_id"]) != int(coverage_item["shard_id"]):
            raise ValueError("shard id mismatch during reassembly")
        if int(payload["offset"]) != int(coverage_item["offset"]):
            raise ValueError("shard offset mismatch during reassembly")
        parameters = payload["parameters"].detach().cpu().reshape(-1)
        if int(parameters.numel()) != int(coverage_item["length"]):
            raise ValueError("shard length mismatch during reassembly")
        pieces.append(parameters.contiguous())

    vector = torch.cat(pieces)
    digest = hashlib.sha256(vector.numpy().tobytes()).hexdigest()
    if digest != declaration["parameter_vector_sha256"]:
        raise ValueError("reassembled parameter vector checksum mismatch")

    state_dict: dict[str, torch.Tensor] = {}
    for layout_item in declaration["parameter_layout"]:
        offset = int(layout_item["offset"])
        numel = int(layout_item["numel"])
        shape = tuple(int(value) for value in layout_item["shape"])
        state_dict[layout_item["key"]] = vector[offset : offset + numel].reshape(shape).clone()
    return state_dict


def manifest_fingerprint(manifest: dict[str, Any]) -> str:
    return sha256_text(canonical_json(manifest))


def plan_delivery_order(
    samples: list[dict[str, Any]],
    strategy: str,
    seed: int,
) -> list[str]:
    by_delivery = sorted(samples, key=lambda sample: (int(sample["delivery_order"]), sample["sample_id"]))
    ids = [sample["sample_id"] for sample in by_delivery]
    if strategy == "manifest_delivery":
        return ids
    if strategy == "shuffle":
        rng = np.random.default_rng(seed)
        permutation = rng.permutation(len(ids))
        return [ids[int(index)] for index in permutation]
    raise ValueError(f"unsupported delivery strategy: {strategy}")


def _intra_order(
    sample_ids: list[str],
    samples_by_id: dict[str, dict[str, Any]],
    strategy: str,
    seed: int,
    shard_id: int,
) -> list[str]:
    if strategy == "delivery_forward":
        return list(sample_ids)
    if strategy == "reverse":
        return list(reversed(sample_ids))
    if strategy == "sample_id_asc":
        return sorted(sample_ids)
    if strategy == "barcode_asc":
        return sorted(sample_ids, key=lambda sid: (samples_by_id[sid]["barcode"], sid))
    if strategy == "hash":
        def hash_key(sample_id: str) -> str:
            return hashlib.sha256(f"{seed}:{shard_id}:{sample_id}".encode("utf-8")).hexdigest()

        return sorted(sample_ids, key=hash_key)
    raise ValueError(f"unsupported intra-shard order: {strategy}")


def plan_shards(
    manifest: dict[str, Any],
    shard_count: int,
    delivery_strategy: str,
    delivery_seed: int,
    intra_strategy: str,
    intra_seed: int,
) -> tuple[list[str], list[dict[str, Any]]]:
    samples = manifest["samples"]
    samples_by_id = {sample["sample_id"]: sample for sample in samples}
    delivery_ids = plan_delivery_order(samples, delivery_strategy, delivery_seed)
    if len(delivery_ids) != len(samples) or len(set(delivery_ids)) != len(delivery_ids):
        raise ValueError("delivery order must contain every sample exactly once")

    chunks = np.array_split(np.asarray(delivery_ids, dtype=object), shard_count)
    plans: list[dict[str, Any]] = []
    for shard_id, chunk in enumerate(chunks):
        base_ids = [str(sample_id) for sample_id in chunk.tolist()]
        ordered_ids = _intra_order(
            base_ids,
            samples_by_id,
            intra_strategy,
            intra_seed,
            shard_id,
        )
        plans.append(
            {
                "shard_id": shard_id,
                "base_delivery_ids": base_ids,
                "sample_ids": ordered_ids,
                "intra_order_strategy": intra_strategy,
                "intra_seed": intra_seed,
            }
        )
    planned_ids = [sample_id for plan in plans for sample_id in plan["sample_ids"]]
    if sorted(planned_ids) != sorted(delivery_ids):
        raise RuntimeError("shard planning lost or duplicated samples")
    return delivery_ids, plans


def build_snapshot(
    *,
    run_id: str,
    root: Path,
    batch_name: str,
    manifest: dict[str, Any],
    declaration: dict[str, Any],
    delivery_strategy: str,
    delivery_seed: int,
    intra_strategy: str,
    intra_seed: int,
    delivery_order_ids: list[str],
    shard_plans: list[dict[str, Any]],
    model_info: dict[str, Any] | None,
) -> dict[str, Any]:
    return {
        "snapshot_format_version": SNAPSHOT_FORMAT_VERSION,
        "semantics_version": SEMANTICS_VERSION,
        "kernel_version": __import__("parcel_shard_kernel").__version__,
        "run_id": run_id,
        "created_at_utc": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(),
        "batch": {
            "batch_name": batch_name,
            "batch_id": manifest.get("batch_id"),
            "sample_count": manifest["sample_count"],
            "manifest_schema_version": manifest.get("schema_version"),
            "manifest_fingerprint": manifest_fingerprint(manifest),
            "seed": manifest.get("seed"),
        },
        "model": model_info or {},
        "shard_declaration": declaration,
        "ordering": {
            "delivery_strategy": delivery_strategy,
            "delivery_seed": delivery_seed,
            "delivery_order_ids": delivery_order_ids,
            "intra_order_strategy": intra_strategy,
            "intra_seed": intra_seed,
            "shard_plans": shard_plans,
        },
        "acceptance_thresholds": {
            "confidence_tolerance": 1e-4,
            "p99_confidence_tolerance_for_shards_ge_4": 1e-5,
            "outlier_rate_limit": 0.001,
        },
    }


def assert_snapshot_compatible(snapshot: dict[str, Any], manifest: dict[str, Any], declaration: dict[str, Any]) -> None:
    version = snapshot.get("snapshot_format_version")
    if version not in {"1.0"}:
        raise ValueError(f"refuse to mix unsupported snapshot version: {version!r}")
    if snapshot.get("semantics_version") != SEMANTICS_VERSION:
        raise ValueError(
            "refuse to mix shard reassembly semantics: "
            f"{snapshot.get('semantics_version')!r} != {SEMANTICS_VERSION!r}"
        )
    if snapshot["batch"]["manifest_fingerprint"] != manifest_fingerprint(manifest):
        raise ValueError("snapshot batch fingerprint does not match current manifest")
    if int(snapshot["shard_declaration"]["shard_count"]) != int(declaration["shard_count"]):
        raise ValueError("snapshot shard declaration version/count mismatch")
    if snapshot["shard_declaration"]["parameter_vector_sha256"] != declaration["parameter_vector_sha256"]:
        raise ValueError("snapshot parameter coverage fingerprint mismatch")
