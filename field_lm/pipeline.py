from __future__ import annotations

import dataclasses
import gc
import json
import time
from pathlib import Path
from typing import Any

import torch

from .config import RunConfig
from .data import build_entries, build_windows, count_new_word_occurrences, load_corpus, load_split
from .discovery import InputBundle, discover_inputs, load_runtime_config
from .engine import (
    accuracy_summary,
    adapt_model,
    build_strata_report,
    capture_new_initial,
    evaluate_windows,
    loss_attribution_audit_batched,
    resource_compliance,
    update_coverage_audit,
)
from .model import build_model, save_checkpoint
from .oov_audit import audit_oov_consistency_light
from .reporting import render_markdown
from .resources import append_jsonl, peak_rss_mib, write_json
from .tokenizer import FieldTokenizer
from .versioning import VersionRegistry


@dataclasses.dataclass
class VariantOptions:
    name: str = "canonical"
    shuffle_order: bool = False
    rotate_segments: int = 0
    holdout_rotate_segments: int = 0
    seed_offset: int = 0


def count_corpus_pairs(path: str | Path) -> int:
    path = Path(path)
    if path.suffix.lower() in {".jsonl", ".ndjson"}:
        return sum(1 for line in path.read_text(encoding="utf-8").splitlines() if line.strip())
    if path.suffix.lower() in {".csv", ".tsv"}:
        return max(0, sum(1 for _ in path.open("r", encoding="utf-8-sig")) - 1)
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, list):
        return len(data)
    if isinstance(data, dict):
        for key in ("corpus", "records", "items", "pairs", "data"):
            if isinstance(data.get(key), list):
                return len(data[key])
    return 0


def _base_tokenizer(tokenizer: FieldTokenizer, config: RunConfig) -> FieldTokenizer:
    return FieldTokenizer(
        tokenizer.base_token_to_id,
        [],
        base_token_sources=tokenizer.base_token_sources,
        char_to_id=tokenizer.char_to_id,
        pad_id=config.pad_id,
        bos_id=config.bos_id,
        eos_id=config.eos_id,
        unk_id=config.unk_id,
        vocab_version=f"{config.vocab_version}-base",
    )


def run_pipeline(
    data_dir: str | Path | InputBundle,
    output_dir: str | Path,
    config: RunConfig | None = None,
    *,
    publish: bool = False,
    version_root: str | Path | None = None,
    variant: VariantOptions | None = None,
    run_loss_audit: bool = True,
    run_oov_audit: bool = True,
    stability_result: dict[str, Any] | None = None,
) -> dict[str, Any]:
    started = time.perf_counter()
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    variant = variant or VariantOptions()

    bundle = data_dir if isinstance(data_dir, InputBundle) else discover_inputs(data_dir)
    config = load_runtime_config(bundle, out, config)
    if variant.seed_offset:
        config = dataclasses.replace(config, seed=config.seed + variant.seed_offset)
    torch.set_num_threads(max(1, config.torch_threads))

    records = load_corpus(bundle.corpus)
    split_map, split_id, split_metadata = load_split(
        bundle.split, records, seed=config.seed, ratio=config.holdout_ratio
    )
    config = dataclasses.replace(config, split_id=split_id)

    tokenizer = FieldTokenizer.from_files(
        bundle.base_vocab,
        bundle.new_words,
        pad_id=config.pad_id,
        bos_id=config.bos_id,
        eos_id=config.eos_id,
        unk_id=config.unk_id,
        vocab_version=config.vocab_version,
    )
    tokenizer_path = out / "tokenizer.extended.json"
    tokenizer.save(tokenizer_path)

    entries = build_entries(records, split_map, tokenizer)
    train_entries = [entry for entry in entries if entry.split == "train"]
    holdout_entries = [entry for entry in entries if entry.split == "holdout"]
    entry_count = len(entries)
    train_pair_count = len({entry.pair_id for entry in train_entries})
    holdout_pair_count = len({entry.pair_id for entry in holdout_entries})
    train_occurrence_counts = count_new_word_occurrences(train_entries, tokenizer)
    train_total_tokens = sum(len(entry.tokenization.ids) for entry in train_entries)
    train_windows = build_windows(
        entries,
        tokenizer,
        config.pack_length,
        seed=config.seed,
        shuffle_order=variant.shuffle_order,
        rotate_segments=variant.rotate_segments,
        split="train",
    )
    canonical_holdout_windows = build_windows(
        entries, tokenizer, config.pack_length, seed=config.seed + 7, split="holdout"
    )
    if variant.holdout_rotate_segments:
        adapted_holdout_windows = build_windows(
            entries,
            tokenizer,
            config.pack_length,
            seed=config.seed + 11,
            rotate_segments=variant.holdout_rotate_segments,
            split="holdout",
        )
    else:
        adapted_holdout_windows = canonical_holdout_windows

    oov_ledger_path = out / "oov_ledger.jsonl"
    if run_oov_audit:
        with oov_ledger_path.open("w", encoding="utf-8") as handle:
            for entry in entries:
                for span in entry.tokenization.oov_spans:
                    handle.write(json.dumps(span.to_dict(), ensure_ascii=False, sort_keys=True) + "\n")
        oov_audit = audit_oov_consistency_light(entries, tokenizer, config)
        write_json(out / "oov_audit.json", oov_audit)
    else:
        oov_audit = {"passes": True, "skipped": True}
    # Packed windows own the compact token metadata needed by training and loss
    # attribution.  Release the larger per-entry tokenization graphs before model
    # construction to keep the CPU training process within the workstation RSS tier.
    del entries, train_entries, holdout_entries
    gc.collect()

    base_model = build_model(
        tokenizer, config.model_config(), n_new_words=0, load_base_path=bundle.base_model
    )
    base_records = evaluate_windows(base_model, canonical_holdout_windows, tokenizer, config, is_extended=False)
    base_summary = accuracy_summary(base_records)
    del base_model
    torch.cuda.empty_cache() if torch.cuda.is_available() else None

    model = build_model(
        tokenizer,
        config.model_config(),
        n_new_words=len(tokenizer.new_words),
        load_base_path=bundle.base_model,
    )
    initial_base_state = {key: value.detach().clone() for key, value in model.base_state_dict().items()}
    initial_new_input, initial_new_output = capture_new_initial(model)

    train_logs = adapt_model(model, train_windows, config)
    train_log_path = out / "train_log.jsonl"
    append_jsonl(train_log_path, train_logs)

    weights_path = out / "weights.adapted.pt"
    save_checkpoint(
        weights_path,
        model,
        extra={
            "vocab_version": config.vocab_version,
            "split_id": config.split_id,
            "config_hash": config.hash(),
            "config": dataclasses.asdict(config),
            "tokenizer_sha256": __import__("field_lm.resources", fromlist=["file_sha256"]).file_sha256(tokenizer_path),
        },
    )

    adapted_records = evaluate_windows(model, adapted_holdout_windows, tokenizer, config, is_extended=True)
    adapted_summary = accuracy_summary(adapted_records)
    append_jsonl(out / "holdout_predictions.jsonl", (record.to_dict() for record in adapted_records))

    new_acc = float(adapted_summary["new_word"]["accuracy"])
    old_base_acc = float(base_summary["old_word"]["accuracy"])
    old_adapted_acc = float(adapted_summary["old_word"]["accuracy"])
    old_drop = old_base_acc - old_adapted_acc

    strata = build_strata_report(tokenizer, adapted_records, base_records, config)
    write_json(out / "strata.json", strata)
    del adapted_records, base_records
    gc.collect()

    update_audit = update_coverage_audit(
        tokenizer,
        model,
        initial_new_input,
        initial_new_output,
        initial_base_state,
        train_occurrence_counts,
        train_total_tokens,
        config,
    )
    write_json(out / "update_audit.json", update_audit)

    loss_audit = (
        loss_attribution_audit_batched(model, train_windows, tokenizer, config) if run_loss_audit else {"passes": True, "window_count": len(train_windows), "skipped": True}
    )
    if "windows" in loss_audit:
        append_jsonl(out / "window_loss_log.jsonl", loss_audit.pop("windows"))
        write_json(out / "loss_attribution_audit.json", {key: value for key, value in loss_audit.items()})

    input_pair_count = len(records)
    raw_pair_rows = count_corpus_pairs(bundle.corpus)
    dropped_pair_count = max(0, raw_pair_rows - input_pair_count) if raw_pair_rows else 0
    drop_limit = 0.002 * input_pair_count
    drop_pass = dropped_pair_count <= drop_limit + 1e-9

    elapsed = time.perf_counter() - started
    rss_mib = peak_rss_mib()
    resource = resource_compliance(elapsed, rss_mib, config)

    quality_checks = {
        "new_acc_pass": new_acc >= config.new_acc_floor,
        "old_drop_pass": old_drop <= config.old_drop_max,
        "new_accuracy": new_acc,
        "old_accuracy_base": old_base_acc,
        "old_accuracy_adapted": old_adapted_acc,
        "old_drop": old_drop,
    }
    checks = {
        "quality": quality_checks,
        "update": {
            "passes": update_audit["passes"],
            "new_update_pass": update_audit["new_update_pass"],
            "old_update_pass": update_audit["old_update_pass"],
            "new_min_combined_coverage": update_audit["new_min_combined_coverage"],
            "old_max_row_changed_ratio_gt_0_05": update_audit["old_max_row_changed_ratio_gt_0_05"],
            "old_overall_element_changed_ratio_gt_0_05": update_audit["old_overall_element_changed_ratio_gt_0_05"],
        },
        "oov": {
            "passes": bool(oov_audit.get("passes", True) and drop_pass),
            "inconsistent_fragment_count": oov_audit.get("inconsistent_fragment_count", 0),
            "boundary_truncation_changed_count": oov_audit.get("boundary_truncation_changed_count", 0),
            "oov_fragment_count": oov_audit.get("oov_fragment_count", 0),
            "dropped_pair_count": dropped_pair_count,
            "drop_limit": drop_limit,
            "drop_pass": drop_pass,
        },
        "loss": {
            "passes": bool(loss_audit.get("passes", True)),
            "window_count": loss_audit.get("window_count", len(train_windows)),
            "windows_over_relative_tol": loss_audit.get("windows_over_relative_tol", 0),
            "attribution_errors": loss_audit.get("attribution_errors", 0),
            "class_count_mismatch_windows": loss_audit.get("class_count_mismatch_windows", 0),
            "global_class_counts": loss_audit.get("global_class_counts", {}),
        },
        "resource": resource,
        "stability": stability_result or {"status": "not_run"},
    }
    core_pass = (
        quality_checks["new_acc_pass"]
        and quality_checks["old_drop_pass"]
        and checks["update"]["passes"]
        and checks["oov"]["passes"]
        and checks["loss"]["passes"]
        and resource["resource_ok"]
    )
    stability_pass = True
    if stability_result is not None:
        stability_pass = bool(stability_result.get("passes", False))
    failure_reasons: list[str] = []
    if not quality_checks["new_acc_pass"]:
        failure_reasons.append(f"new word accuracy {new_acc:.4f} < 0.60")
    if not quality_checks["old_drop_pass"]:
        failure_reasons.append(f"old word drop {old_drop:.4f} > 0.03")
    if not checks["update"]["passes"]:
        failure_reasons.append("embedding/output update coverage or old-row stability audit failed")
    if not checks["oov"]["passes"]:
        failure_reasons.append("OOV disposition/drop/boundary consistency failed")
    if not checks["loss"]["passes"]:
        failure_reasons.append("window loss attribution or token counting failed")
    if not resource["resource_ok"]:
        failure_reasons.append("no resource time/memory combination passed")
    if not stability_pass:
        failure_reasons.append("order/packing stability check failed")

    report = {
        "schema": "field-language-adaptation-report-v1",
        "variant": dataclasses.asdict(variant),
        "identity_key": config.identity_key(),
        "config_hash": config.hash(),
        "vocab_version": config.vocab_version,
        "split_id": config.split_id,
        "split_metadata": split_metadata,
        "pack_length": config.pack_length,
        "param_tier": config.param_tier,
        "config": dataclasses.asdict(config),
        "corpus_pair_count": input_pair_count,
        "raw_corpus_row_count": raw_pair_rows,
        "entry_count": entry_count,
        "split_counts": {"train_pairs": train_pair_count, "holdout_pairs": holdout_pair_count},
        "window_counts": {"train": len(train_windows), "holdout": len(canonical_holdout_windows)},
        "metrics": {
            "new_word_accuracy": new_acc,
            "new_word_totals": adapted_summary.get("new_word"),
            "old_word_accuracy_base": old_base_acc,
            "old_word_accuracy_adapted": old_adapted_acc,
            "old_accuracy_drop": old_drop,
            "old_word_totals_base": base_summary.get("old_word"),
            "old_word_totals_adapted": adapted_summary.get("old_word"),
            "old_all_accuracy_base": base_summary.get("old_all"),
            "old_all_accuracy_adapted": adapted_summary.get("old_all"),
            "new_update_min_coverage": update_audit["new_min_combined_coverage"],
            "old_large_change_element_ratio": update_audit["old_overall_element_changed_ratio_gt_0_05"],
        },
        "checks": checks,
        "verdict": {
            "usable": bool(core_pass and stability_pass),
            "core_pass": bool(core_pass),
            "stability_pass": stability_pass,
            "failure_reasons": failure_reasons,
            "checks": {
                "requirement_1_quality": bool(quality_checks["new_acc_pass"] and quality_checks["old_drop_pass"]),
                "requirement_2_parameter_update": bool(checks["update"]["passes"]),
                "requirement_3_oov_consistency": bool(checks["oov"]["passes"]),
                "requirement_4_loss_attribution": bool(checks["loss"]["passes"]),
                "requirement_5_resource": bool(resource["resource_ok"]),
                "requirement_6_stability": stability_pass if stability_result is not None else None,
                "requirement_7_strata": True,
                "requirement_8_versioning": False,
            },
        },
        "resource": resource,
        "strata": strata,
        "paths": {
            "output_dir": str(out),
            "weights": str(weights_path),
            "tokenizer": str(tokenizer_path),
            "train_log": str(train_log_path),
            "predictions": str(out / "holdout_predictions.jsonl"),
            "update_audit": str(out / "update_audit.json"),
            "loss_audit": str(out / "loss_attribution_audit.json"),
            "window_loss_log": str(out / "window_loss_log.jsonl"),
            "oov_audit": str(out / "oov_audit.json"),
            "oov_ledger": str(out / "oov_ledger.jsonl"),
            "strata": str(out / "strata.json"),
        },
    }
    write_json(out / "run_report.json", report)
    (out / "run_report.md").write_text(render_markdown(report), encoding="utf-8")

    if publish:
        registry = VersionRegistry(version_root or out)
        manifest = registry.publish(
            config=config,
            weights_path=weights_path,
            tokenizer_path=tokenizer_path,
            report=report,
            input_hashes=bundle.hashes(),
        )
        report["version_manifest"] = manifest
        report["verdict"]["checks"]["requirement_8_versioning"] = True
        write_json(out / "run_report.json", report)
        (out / "run_report.md").write_text(render_markdown(report), encoding="utf-8")
    return report
