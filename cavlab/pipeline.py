"""分析流水线：装载校验 -> 逐段谱分析/细化 -> 测点工况聚合 -> 模板匹配
-> 持久化（运行目录 + 测点工况版本）-> 回读重算。
"""

from __future__ import annotations

import hashlib
import json
import secrets
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

from .config import config_sha256, resolve_path
from .match import match_observation
from .refine import refine_main_frequency
from .spectrum import band_energies_from_power, analyze_recording
from .validate import load_condition_labels, serializable_loading, validate_dataset


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def new_run_id() -> str:
    return "run_" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "_" + secrets.token_hex(3)


def to_jsonable(obj: Any) -> Any:
    """把 numpy 标量/数组与嵌套结构转为 JSON 可序列化对象（跳过下划线内部字段）。"""
    if isinstance(obj, dict):
        return {key: to_jsonable(value) for key, value in obj.items() if not str(key).startswith("_")}
    if isinstance(obj, (list, tuple)):
        return [to_jsonable(value) for value in obj]
    if isinstance(obj, np.bool_):
        return bool(obj)
    if isinstance(obj, np.integer):
        return int(obj)
    if isinstance(obj, np.floating):
        return float(obj)
    if isinstance(obj, np.ndarray):
        return obj.tolist()
    return obj


def analyze_waveforms(wave_dir: str | Path, cfg: dict[str, Any],
                      templates: dict[str, Any],
                      labels: dict[str, dict[str, str]] | None = None) -> dict[str, Any]:
    """对一个波形目录执行完整分析，返回含内存数组的分析结果。"""
    if labels is None:
        labels = load_condition_labels(resolve_path(cfg, "labels"))
    loading = validate_dataset(wave_dir, cfg, labels)
    bands = templates["bands"]

    segments: list[dict[str, Any]] = []
    for row in loading["rows"]:
        if row["status"] != "OK":
            continue
        meta = row["_meta"]
        segment = analyze_recording(meta["signal"], meta["fs_hz"], cfg, bands)
        segment["record"] = {
            "file": row["file"],
            "record_id": row["record_id"],
            "point_id": row["point_id"],
            "point_name": row["point_name"],
            "condition_code": row["condition_code"],
            "condition_name": row["condition_name"],
            "channel_id": row["channel_id"],
            "fs_hz": row["fs_hz"],
            "n_samples": row["n_samples"],
        }
        segment["refine"] = refine_main_frequency(segment, cfg, bands)
        segments.append(segment)

    keys = build_key_results(segments, templates, cfg)
    return {"loading": loading, "segments": segments, "keys": keys, "templates": templates}


def build_key_results(segments: list[dict[str, Any]], templates: dict[str, Any],
                      cfg: dict[str, Any]) -> list[dict[str, Any]]:
    """按 测点+工况 聚合通道观测向量并执行模板匹配。"""
    bands = templates["bands"]
    gate = float(cfg["silence"]["energy_gate"])
    groups: dict[tuple[str, str], list[tuple[int, dict[str, Any]]]] = {}
    for index, segment in enumerate(segments):
        record = segment["record"]
        key = (record["point_id"], record["condition_code"])
        groups.setdefault(key, []).append((index, segment))

    key_results: list[dict[str, Any]] = []
    for (point_id, condition_code), members in sorted(groups.items()):
        member_segments = [item[1] for item in members]
        segment_indexes = [item[0] for item in members]
        freqs = member_segments[0]["_freqs_array"]
        power_key = np.mean([segment["_power_array"] for segment in member_segments], axis=0)
        energies, total_energy, _ = band_energies_from_power(power_key, freqs, bands)
        raw_energy = float(np.mean([segment["raw_energy"] for segment in member_segments]))
        silent = raw_energy < gate or all(segment["silent"] for segment in member_segments)

        if silent:
            ratios: list[float | None] = [None for _ in bands]
            match = match_observation([0.0] * len(bands), templates, cfg, silent=True)
        else:
            ratios = [float(energy / total_energy) if total_energy > 0 else 0.0
                      for energy in energies]
            match = match_observation(ratios, templates, cfg, silent=False)

        representative_pos = int(np.argmax([segment["raw_energy"] for segment in member_segments]))
        representative = member_segments[representative_pos]
        rep_refine = representative["refine"]
        first_record = representative["record"]

        key_results.append({
            "key_id": f"{point_id}__{condition_code}",
            "point_id": point_id,
            "point_name": first_record["point_name"],
            "condition_code": condition_code,
            "condition_name": first_record["condition_name"],
            "segment_count": len(member_segments),
            "segment_indexes": segment_indexes,
            "record_ids": [segment["record"]["record_id"] for segment in member_segments],
            "channel_ids": [segment["record"]["channel_id"] for segment in member_segments],
            "fs_hz": float(member_segments[0]["fs_hz"]),
            "raw_energy": raw_energy,
            "silent": bool(silent),
            "marker": cfg["silence"]["marker"] if silent else None,
            "band_ids": [band["band_id"] for band in bands],
            "band_names": [band["name"] for band in bands],
            "band_energies": [float(value) for value in energies],
            "total_energy": float(total_energy),
            "ratios": ratios,
            "main_freq_coarse_hz": float(rep_refine["coarse_freq_hz"]),
            "main_freq_refined_hz": float(rep_refine["f_refined_hz"]),
            "representative_record_id": representative["record"]["record_id"],
            "representative_channel_id": representative["record"]["channel_id"],
            "refine": to_jsonable(rep_refine),
            "match": match,
        })
    return key_results


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _update_registry(registry_path: Path, entry: dict[str, Any]) -> None:
    if registry_path.exists():
        registry = json.loads(registry_path.read_text(encoding="utf-8"))
    else:
        registry = {"schema": "cavlab.registry/v1", "runs": []}
    registry["runs"].append(entry)
    _write_json(registry_path, registry)


def persist_run(analysis: dict[str, Any], cfg: dict[str, Any], runs_dir: Path | str,
                registry_path: Path | str, pointer_path: Path | str | None = None,
                kind: str = "field", run_id: str | None = None) -> tuple[str, Path]:
    """把一次完整分析写入独立运行目录（不可变历史），并登记注册表与最新指针。"""
    runs_dir = Path(runs_dir)
    registry_path = Path(registry_path)
    run_id = run_id or new_run_id()
    run_dir = runs_dir / run_id
    spectra_dir = run_dir / "spectra"
    spectra_dir.mkdir(parents=True, exist_ok=True)

    loading_doc = serializable_loading(analysis["loading"])
    segments_doc = [to_jsonable(segment) for segment in analysis["segments"]]
    keys_doc = [to_jsonable(key) for key in analysis["keys"]]

    meta = {
        "schema": "cavlab.run_meta/v1",
        "run_id": run_id,
        "kind": kind,
        "created_at_utc": utc_now_iso(),
        "app_version": "1.0.0",
        "seed": cfg.get("seed"),
        "config_path": cfg.get("_config_path"),
        "config_sha256": config_sha256(cfg),
        "wave_dir": analysis["loading"]["wave_dir"],
        "counts": {
            "waveform_files": analysis["loading"]["total_files"],
            "ok_files": analysis["loading"]["ok_files"],
            "rejected_files": analysis["loading"]["rejected_files"],
            "segments_analyzed": len(analysis["segments"]),
            "point_condition_keys": len(analysis["keys"]),
        },
    }
    _write_json(run_dir / "run_meta.json", meta)
    _write_json(run_dir / "loading_table.json", loading_doc)
    _write_json(run_dir / "segment_results.json", segments_doc)
    _write_json(run_dir / "key_results.json", keys_doc)

    npz_kwargs: dict[str, np.ndarray] = {}
    for index, segment in enumerate(analysis["segments"]):
        prefix = f"seg{index:03d}"
        npz_kwargs[f"{prefix}_freqs"] = segment["_freqs_array"]
        npz_kwargs[f"{prefix}_amplitude"] = segment["_amplitude_array"]
        npz_kwargs[f"{prefix}_phase"] = segment["_phase_array"]
        npz_kwargs[f"{prefix}_power"] = segment["_power_array"]
    np.savez(spectra_dir / "spectra.npz", **npz_kwargs)

    from .render import render_run_report

    (run_dir / "report.txt").write_text(
        render_run_report(meta, loading_doc, segments_doc, keys_doc, analysis["templates"]),
        encoding="utf-8",
    )
    from .render import write_csv_exports

    write_csv_exports(run_dir, loading_doc, keys_doc)

    _update_registry(registry_path, {
        "run_id": run_id,
        "kind": kind,
        "created_at_utc": meta["created_at_utc"],
        "run_dir": str(run_dir),
        "counts": meta["counts"],
    })
    if pointer_path is not None:
        pointer_path = Path(pointer_path)
        _write_json(pointer_path, {"run_id": run_id, "run_dir": str(run_dir),
                                   "updated_at_utc": utc_now_iso(), "kind": kind})
    return run_id, run_dir


def publish_key_versions(analysis: dict[str, Any], cfg: dict[str, Any],
                           run_id: str, run_dir: Path) -> dict[str, Any]:
    """把每个测点-工况结果按版本写入 results/versions/<key>/vNNN，永不覆盖历史。"""
    results_root = resolve_path(cfg, "results")
    index_path = results_root / "key_index.json"
    if index_path.exists():
        index = json.loads(index_path.read_text(encoding="utf-8"))
    else:
        index = {"schema": "cavlab.key_index/v1", "keys": {}}

    published = []
    for key in analysis["keys"]:
        slug = key["key_id"]
        versions = index["keys"].setdefault(slug, [])
        version_number = len(versions) + 1
        version = f"v{version_number:03d}"
        version_dir = results_root / "versions" / slug / version
        version_dir.mkdir(parents=True, exist_ok=True)

        bundle = {
            "schema": "cavlab.key_version/v1",
            "version": version,
            "key_id": slug,
            "run_id": run_id,
            "run_dir": str(run_dir),
            "created_at_utc": utc_now_iso(),
            "key_result": to_jsonable(key),
        }
        bundle_path = version_dir / "key_result.json"
        _write_json(bundle_path, bundle)
        digest = hashlib.sha256(bundle_path.read_bytes()).hexdigest()

        npz_kwargs: dict[str, np.ndarray] = {}
        for segment_index in key["segment_indexes"]:
            segment = analysis["segments"][segment_index]
            prefix = f"seg{segment_index:03d}"
            npz_kwargs[f"{prefix}_freqs"] = segment["_freqs_array"]
            npz_kwargs[f"{prefix}_amplitude"] = segment["_amplitude_array"]
            npz_kwargs[f"{prefix}_phase"] = segment["_phase_array"]
            npz_kwargs[f"{prefix}_power"] = segment["_power_array"]
        np.savez(version_dir / "spectra.npz", **npz_kwargs)

        entry = {
            "version": version,
            "run_id": run_id,
            "dir": str(version_dir),
            "created_at_utc": bundle["created_at_utc"],
            "content_sha256": digest,
            "decision": key["match"]["decision"],
            "selected_template_id": key["match"].get("selected_template_id"),
            "best_score": key["match"].get("best_score"),
        }
        versions.append(entry)
        _write_json(results_root / "versions" / slug / "latest.json",
                    {"key_id": slug, "latest_version": version, "updated_at_utc": bundle["created_at_utc"]})
        published.append({"key_id": slug, **entry})

    _write_json(index_path, index)
    return index


def find_run_dir(cfg: dict[str, Any], run_id: str | None = None,
                 kind: str = "field") -> Path:
    """按 run_id 定位运行目录；缺省读取 latest 指针或取注册表最新一条。"""
    results_root = resolve_path(cfg, "results")
    if run_id:
        candidates = [results_root / "runs" / run_id,
                      results_root / "acceptance" / "runs" / run_id]
        for candidate in candidates:
            if candidate.exists():
                return candidate
        raise FileNotFoundError(f"找不到运行目录: {run_id}")
    pointer = results_root / "latest_run.json" if kind == "field" else results_root / "acceptance" / "latest_acceptance.json"
    if pointer.exists():
        return Path(json.loads(pointer.read_text(encoding="utf-8"))["run_dir"])
    registry = results_root / "registry.json"
    if registry.exists():
        runs = json.loads(registry.read_text(encoding="utf-8"))["runs"]
        if runs:
            return Path(runs[-1]["run_dir"])
    raise FileNotFoundError("尚无分析运行结果，请先执行 generate 与 analyze")


def readback_run(run_dir: str | Path, cfg: dict[str, Any],
                 templates: dict[str, Any] | None = None) -> dict[str, Any]:
    """回读运行目录中的 NPZ 频谱，重新计算频带能量序列并与首次结果逐字段比对。"""
    run_dir = Path(run_dir)
    if templates is None:
        from .match import load_templates

        templates = load_templates(resolve_path(cfg, "templates"))
    bands = templates["bands"]

    segments_doc = json.loads((run_dir / "segment_results.json").read_text(encoding="utf-8"))
    keys_doc = json.loads((run_dir / "key_results.json").read_text(encoding="utf-8"))
    archive = np.load(run_dir / "spectra" / "spectra.npz")

    segment_checks = []
    max_energy_diff = 0.0
    max_ratio_diff = 0.0
    for index, stored_segment in enumerate(segments_doc):
        prefix = f"seg{index:03d}"
        freqs = archive[f"{prefix}_freqs"]
        power = archive[f"{prefix}_power"]
        energies, total, _ = band_energies_from_power(power, freqs, bands)
        stored_bands = stored_segment["bands"]
        energy_diff = float(np.max(np.abs(energies - np.asarray(stored_bands["energies"], dtype=float))))
        total_diff = abs(float(total) - float(stored_bands["total_energy"]))
        ratio_diffs = []
        marker_ok = True
        for band_index, stored_ratio in enumerate(stored_bands["ratios"]):
            if stored_ratio is None:
                marker_ok = marker_ok and bool(stored_segment.get("silent"))
                continue
            recomputed_ratio = float(energies[band_index] / total) if total > 0 else 0.0
            ratio_diffs.append(abs(recomputed_ratio - float(stored_ratio)))
        ratio_diff = max(ratio_diffs) if ratio_diffs else 0.0
        max_energy_diff = max(max_energy_diff, energy_diff)
        max_ratio_diff = max(max_ratio_diff, ratio_diff)
        passed = energy_diff <= 1e-8 * max(1.0, abs(float(np.max(energies)))) and \
            total_diff <= 1e-8 * max(1.0, abs(float(total))) and ratio_diff <= 1e-10 and marker_ok
        segment_checks.append({
            "segment_index": index,
            "record_id": stored_segment["record"]["record_id"],
            "point_id": stored_segment["record"]["point_id"],
            "condition_code": stored_segment["record"]["condition_code"],
            "channel_id": stored_segment["record"]["channel_id"],
            "silent": bool(stored_segment.get("silent")),
            "energy_max_abs_diff": energy_diff,
            "total_energy_abs_diff": total_diff,
            "ratio_max_abs_diff": ratio_diff,
            "marker_consistent": marker_ok,
            "passed": bool(passed),
        })

    key_checks = []
    key_max_ratio_diff = 0.0
    for stored_key in keys_doc:
        indexes = stored_key["segment_indexes"]
        powers = [archive[f"seg{index:03d}_power"] for index in indexes]
        freqs = archive[f"seg{indexes[0]:03d}_freqs"]
        power_key = np.mean(powers, axis=0)
        energies, total, _ = band_energies_from_power(power_key, freqs, bands)
        ratio_diffs = []
        for band_index, stored_ratio in enumerate(stored_key["ratios"]):
            if stored_ratio is None:
                continue
            recomputed = float(energies[band_index] / total) if total > 0 else 0.0
            ratio_diffs.append(abs(recomputed - float(stored_ratio)))
        ratio_diff = max(ratio_diffs) if ratio_diffs else 0.0
        energy_diff = float(np.max(np.abs(energies - np.asarray(stored_key["band_energies"], dtype=float))))
        key_max_ratio_diff = max(key_max_ratio_diff, ratio_diff)
        key_checks.append({
            "key_id": stored_key["key_id"],
            "energy_max_abs_diff": energy_diff,
            "ratio_max_abs_diff": ratio_diff,
            "passed": bool(ratio_diff <= 1e-10 and energy_diff <= 1e-8 * max(1.0, float(np.max(energies)))),
        })

    all_passed = all(check["passed"] for check in segment_checks) and all(check["passed"] for check in key_checks)
    return {
        "schema": "cavlab.readback/v1",
        "run_dir": str(run_dir),
        "checked_at_utc": utc_now_iso(),
        "segment_count": len(segment_checks),
        "key_count": len(key_checks),
        "max_energy_abs_diff": max_energy_diff,
        "max_ratio_abs_diff": max_ratio_diff,
        "key_max_ratio_abs_diff": key_max_ratio_diff,
        "all_passed": bool(all_passed),
        "segment_checks": segment_checks,
        "key_checks": key_checks,
    }


def load_latest_field_result(cfg: dict[str, Any], run_id: str | None = None) -> dict[str, Any]:
    """供 view 使用：读取某次（默认最新）字段运行的全部 JSON 结果。"""
    run_dir = find_run_dir(cfg, run_id, kind="field")
    meta = json.loads((run_dir / "run_meta.json").read_text(encoding="utf-8"))
    loading = json.loads((run_dir / "loading_table.json").read_text(encoding="utf-8"))
    segments = json.loads((run_dir / "segment_results.json").read_text(encoding="utf-8"))
    keys = json.loads((run_dir / "key_results.json").read_text(encoding="utf-8"))
    templates = json.loads(resolve_path(cfg, "templates").read_text(encoding="utf-8"))
    return {"run_dir": run_dir, "meta": meta, "loading": loading,
            "segments": segments, "keys": keys, "templates": templates}
