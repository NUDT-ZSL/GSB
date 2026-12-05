from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .model import CacheEntry, CacheState, LayerSpec, Manifest
from .topology import TopologyResult, transitive_dependents
from .utils import sha256_file


STATUS_PASSED = "PASSED"
STATUS_FAILED = "FAILED"
STATUS_UNCHECKED = "UNCHECKED"

STATUS_LABELS = {
    STATUS_PASSED: "通过",
    STATUS_FAILED: "失败",
    STATUS_UNCHECKED: "未校验",
}

FAILURE_SILENT_CORRUPTION = "SILENT_CORRUPTION"
FAILURE_CACHE_GAP = "CACHE_GAP"
FAILURE_LENGTH_MISMATCH = "LENGTH_MISMATCH"

FAILURE_LABELS = {
    FAILURE_SILENT_CORRUPTION: "静默损坏",
    FAILURE_CACHE_GAP: "缓存缺口",
    FAILURE_LENGTH_MISMATCH: "长度不一致",
}


@dataclass(frozen=True)
class ObservedCacheLayer:
    length: int | None
    fingerprint: str | None
    source: str
    resolved_path: str | None


def effective_observation(entry: CacheEntry, cache_path: Path) -> ObservedCacheLayer:
    if entry.path:
        candidate = Path(entry.path)
        if not candidate.is_absolute():
            candidate = cache_path.parent / candidate
        if candidate.is_file():
            return ObservedCacheLayer(
                length=candidate.stat().st_size,
                fingerprint=sha256_file(candidate),
                source="cache_blob",
                resolved_path=str(candidate),
            )
        return ObservedCacheLayer(
            length=entry.length,
            fingerprint=entry.fingerprint,
            source="blob_missing",
            resolved_path=str(candidate),
        )
    return ObservedCacheLayer(
        length=entry.length,
        fingerprint=entry.fingerprint,
        source="cache_metadata",
        resolved_path=None,
    )


def inspect_layer(
    spec: LayerSpec, cache: CacheState, active_version: str | None = None
) -> dict[str, Any]:
    entries = [entry for entry in cache.by_layer().get(spec.layer_id, []) if entry.present]
    observations = [(entry, effective_observation(entry, cache.path)) for entry in entries]

    for entry, observed in observations:
        if observed.source == "blob_missing":
            continue
        if observed.fingerprint == spec.fingerprint and observed.length == spec.length:
            return {
                "status": STATUS_PASSED,
                "failure_type": None,
                "observed_length": observed.length,
                "observed_fingerprint": observed.fingerprint,
                "observation_source": observed.source,
                "cache_entry_path": entry.path,
                "cache_source_version": entry.source_version,
            }

    if not observations:
        return {
            "status": STATUS_FAILED,
            "failure_type": FAILURE_CACHE_GAP,
            "reason": "本地缓存中不存在该层",
            "observed_length": None,
            "observed_fingerprint": None,
            "observation_source": "absent",
            "cache_entry_path": None,
            "cache_source_version": None,
        }

    current_observations = [
        (entry, observed)
        for entry, observed in observations
        if active_version is None or entry.source_version == active_version
    ]
    representative_entry, observed = (
        current_observations[0] if current_observations else observations[0]
    )
    if observed.source == "blob_missing":
        return {
            "status": STATUS_FAILED,
            "failure_type": FAILURE_CACHE_GAP,
            "reason": "缓存状态存在但层内容文件缺失",
            "observed_length": observed.length,
            "observed_fingerprint": observed.fingerprint,
            "observation_source": observed.source,
            "cache_entry_path": representative_entry.path,
            "cache_source_version": representative_entry.source_version,
        }

    if observed.fingerprint != spec.fingerprint:
        if observed.length == spec.length:
            failure_type = FAILURE_SILENT_CORRUPTION
            reason = "指纹不一致且字节长度一致，判定为静默损坏"
        else:
            failure_type = FAILURE_LENGTH_MISMATCH
            reason = (
                f"指纹不一致且长度不一致: 期望 {spec.length}，实际 {observed.length}"
            )
    else:
        failure_type = FAILURE_LENGTH_MISMATCH
        reason = f"指纹匹配但字节长度不一致: 期望 {spec.length}，实际 {observed.length}"

    return {
        "status": STATUS_FAILED,
        "failure_type": failure_type,
        "reason": reason,
        "observed_length": observed.length,
        "observed_fingerprint": observed.fingerprint,
        "observation_source": observed.source,
        "cache_entry_path": representative_entry.path,
        "cache_source_version": representative_entry.source_version,
    }


def _timed_inspect(spec: LayerSpec, cache: CacheState) -> tuple[dict[str, Any], float]:
    start = time.perf_counter_ns()
    result = inspect_layer(spec, cache)
    elapsed_ms = (time.perf_counter_ns() - start) / 1_000_000
    return result, elapsed_ms


def verify_manifest(manifest: Manifest, cache: CacheState, topology: TopologyResult) -> dict[str, Any]:
    started_at = time.perf_counter_ns()
    results_by_id: dict[str, dict[str, Any]] = {}
    sequence: list[dict[str, Any]] = []
    diagnostics: list[dict[str, Any]] = []
    root_cause_by_id: dict[str, str] = {}
    first_failure: dict[str, Any] | None = None
    check_time_sum_ms = 0.0

    for position, layer_id in enumerate(topology.order, start=1):
        spec = manifest.layer_by_id(layer_id)
        assert spec is not None
        blocker_dependency: str | None = None
        root_cause_id: str | None = None
        for dependency in spec.depends_on:
            dependency_result = results_by_id.get(dependency)
            if dependency_result is None:
                continue
            if dependency_result["status"] == STATUS_FAILED:
                blocker_dependency = dependency
                root_cause_id = dependency_result["layer_id"]
                break
            if dependency_result["status"] == STATUS_UNCHECKED:
                blocker_dependency = dependency
                root_cause_id = root_cause_by_id.get(dependency, dependency)
                break

        item: dict[str, Any] = {
            "position": position,
            "layer_id": layer_id,
            "manifest_index": spec.manifest_index + 1,
            "name": spec.name,
            "length": spec.length,
            "declared_fingerprint": spec.fingerprint,
            "depends_on": list(spec.depends_on),
        }

        if blocker_dependency is not None:
            item.update(
                {
                    "status": STATUS_UNCHECKED,
                    "status_label": STATUS_LABELS[STATUS_UNCHECKED],
                    "failure_type": None,
                    "reason": "上游失败层未通过，依赖路径停止校验",
                    "blocked_by_dependency": blocker_dependency,
                    "root_cause_layer_id": root_cause_id,
                    "check_elapsed_ms": 0.0,
                }
            )
            root_cause_by_id[layer_id] = root_cause_id or blocker_dependency
            sequence.append(item)
            results_by_id[layer_id] = item
            continue

        inspection, elapsed_ms = _timed_inspect(spec, cache)
        check_time_sum_ms += elapsed_ms
        item["check_elapsed_ms"] = round(elapsed_ms, 6)
        item.update(inspection)
        item["status_label"] = STATUS_LABELS[inspection["status"]]

        if inspection["status"] == STATUS_PASSED:
            sequence.append(item)
            results_by_id[layer_id] = item
            continue

        root_cause_by_id[layer_id] = layer_id
        diagnosis = {
            "diagnosis_id": f"D-{len(diagnostics) + 1:03d}",
            "layer_id": layer_id,
            "sequence_position": position,
            "manifest_index": spec.manifest_index + 1,
            "failure_type": inspection["failure_type"],
            "failure_type_label": FAILURE_LABELS.get(
                inspection["failure_type"], inspection["failure_type"]
            ),
            "reason": inspection["reason"],
            "expected_length": spec.length,
            "actual_length": inspection["observed_length"],
            "expected_fingerprint": spec.fingerprint,
            "actual_fingerprint": inspection["observed_fingerprint"],
            "observation_source": inspection["observation_source"],
            "cache_entry_path": inspection["cache_entry_path"],
            "cache_source_version": inspection["cache_source_version"],
        }
        diagnostics.append(diagnosis)
        item["diagnosis_id"] = diagnosis["diagnosis_id"]
        if first_failure is None:
            first_failure = {
                "layer_id": layer_id,
                "position": position,
                "manifest_index": spec.manifest_index + 1,
                "failure_type": diagnosis["failure_type"],
                "failure_type_label": diagnosis["failure_type_label"],
                "reason": diagnosis["reason"],
            }
        sequence.append(item)
        results_by_id[layer_id] = item

    for diagnosis in diagnostics:
        root_id = diagnosis["layer_id"]
        downstream = transitive_dependents(root_id, topology.dependents)
        closure_set = {root_id} | downstream
        closure_ordered = [layer_id for layer_id in topology.order if layer_id in closure_set]
        diagnosis["affected_dependent_layers"] = [
            layer_id for layer_id in closure_ordered if layer_id != root_id
        ]
        diagnosis["affected_closure"] = closure_ordered
        diagnosis["affected_closure_size"] = len(closure_ordered)
        diagnosis["blocked_dependent_count"] = len(downstream)

    by_type: dict[str, dict[str, Any]] = {}
    for diagnosis in diagnostics:
        failure_type = diagnosis["failure_type"]
        summary = by_type.setdefault(
            failure_type,
            {
                "failure_type": failure_type,
                "failure_type_label": diagnosis["failure_type_label"],
                "diagnostic_count": 0,
                "diagnostic_layer_ids": [],
                "affected_closure_union": [],
                "union_closure_size": 0,
                "per_diagnosis_closure_size_sum": 0,
                "blocked_dependent_count_union": 0,
            },
        )
        summary["diagnostic_count"] += 1
        summary["diagnostic_layer_ids"].append(diagnosis["layer_id"])
        summary["per_diagnosis_closure_size_sum"] += diagnosis["affected_closure_size"]

    for failure_type, summary in by_type.items():
        closures = [
            set(diagnosis["affected_closure"])
            for diagnosis in diagnostics
            if diagnosis["failure_type"] == failure_type
        ]
        union_closure: set[str] = set().union(*closures) if closures else set()
        summary["affected_closure_union"] = [
            layer_id for layer_id in topology.order if layer_id in union_closure
        ]
        summary["union_closure_size"] = len(union_closure)
        summary["blocked_dependent_count_union"] = len(
            union_closure - set(summary["diagnostic_layer_ids"])
        )

    passed_layers = [item for item in sequence if item["status"] == STATUS_PASSED]
    failed_layers = [item for item in sequence if item["status"] == STATUS_FAILED]
    unchecked_layers = [item for item in sequence if item["status"] == STATUS_UNCHECKED]

    missing_bytes = sum(
        diagnosis["expected_length"]
        for diagnosis in diagnostics
        if diagnosis["failure_type"] == FAILURE_CACHE_GAP
    )
    silent_corruption_bytes = sum(
        diagnosis["expected_length"]
        for diagnosis in diagnostics
        if diagnosis["failure_type"] == FAILURE_SILENT_CORRUPTION
    )
    length_mismatch_bytes = sum(
        diagnosis["expected_length"]
        for diagnosis in diagnostics
        if diagnosis["failure_type"] == FAILURE_LENGTH_MISMATCH
    )
    total_check_elapsed_ms = (time.perf_counter_ns() - started_at) / 1_000_000

    actual_unchecked_closure_layers = {
        item["layer_id"] for item in unchecked_layers
    }
    expected_unchecked_layers = set()
    for diagnosis in diagnostics:
        expected_unchecked_layers.update(diagnosis["affected_dependent_layers"])
    closure_consistent = actual_unchecked_closure_layers == expected_unchecked_layers

    return {
        "terminal_id": cache.terminal_id,
        "terminal_name": cache.terminal_name,
        "target_version": manifest.target_version,
        "topological_order": topology.order,
        "sequence": sequence,
        "first_failure": first_failure,
        "diagnostics": diagnostics,
        "failure_type_summary": by_type,
        "closure_reconciliation": {
            "diagnostic_entry_total": len(diagnostics),
            "diagnostic_count_sum_by_type": sum(
                item["diagnostic_count"] for item in by_type.values()
            ),
            "failed_root_layer_count": len(failed_layers),
            "unchecked_layer_count": len(unchecked_layers),
            "expected_unchecked_layer_count": len(expected_unchecked_layers),
            "per_diagnosis_closure_size_sum": sum(
                diagnosis["affected_closure_size"] for diagnosis in diagnostics
            ),
            "unique_affected_closure_size": len(
                {layer_id for diagnosis in diagnostics for layer_id in diagnosis["affected_closure"]}
            ),
            "closure_accounting_consistent": closure_consistent,
        },
        "metrics": {
            "layer_total": len(sequence),
            "cache_hit_layer_count": len(passed_layers),
            "cache_hit_layer_ids": [item["layer_id"] for item in passed_layers],
            "failed_layer_count": len(failed_layers),
            "unchecked_layer_count": len(unchecked_layers),
            "verification_wall_elapsed_ms": round(total_check_elapsed_ms, 6),
            "layer_check_time_sum_ms": round(check_time_sum_ms, 6),
            "missing_layer_bytes": missing_bytes,
            "silent_corruption_bytes": silent_corruption_bytes,
            "length_mismatch_bytes": length_mismatch_bytes,
            "network_fetch_bytes_current_manifest": (
                missing_bytes + silent_corruption_bytes + length_mismatch_bytes
            ),
        },
    }
