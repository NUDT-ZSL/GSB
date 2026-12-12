from __future__ import annotations

import math
import random
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Iterable

import torch
import torch.nn.functional as F

from .config import RunConfig
from .data import Entry, PackedWindow, build_windows, count_new_word_occurrences
from .model import ExtensionLanguageModel
from .tokenizer import FieldTokenizer, NewWord


def set_deterministic(seed: int, threads: int) -> None:
    random.seed(seed)
    torch.manual_seed(seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(seed)
    torch.set_num_threads(max(1, int(threads)))
    try:
        torch.use_deterministic_algorithms(True, warn_only=True)
    except TypeError:
        torch.use_deterministic_algorithms(True)


def collate_windows(windows: list[PackedWindow]) -> dict[str, torch.Tensor]:
    return {
        "input_ids": torch.stack([torch.tensor(window.input_ids, dtype=torch.long) for window in windows]),
        "position_ids": torch.stack([torch.tensor(window.position_ids, dtype=torch.long) for window in windows]),
        "segment_ids": torch.stack([torch.tensor(window.segment_ids, dtype=torch.long) for window in windows]),
        "valid_mask": torch.stack([torch.tensor(window.valid_mask, dtype=torch.bool) for window in windows]),
        "targets": torch.stack([torch.tensor(window.targets, dtype=torch.long) for window in windows]),
    }


def token_loss_batch(model: ExtensionLanguageModel, batch: dict[str, torch.Tensor]) -> tuple[torch.Tensor, int, float]:
    logits = model(
        batch["input_ids"],
        position_ids=batch["position_ids"],
        segment_ids=batch["segment_ids"],
        valid_mask=batch["valid_mask"],
    )
    targets = batch["targets"]
    valid = int((targets != -100).sum().item())
    total = F.cross_entropy(
        logits.reshape(-1, logits.shape[-1]),
        targets.reshape(-1),
        ignore_index=-100,
        reduction="sum",
    )
    return total / max(1, valid), valid, float(total.detach().item())


def adapt_model(
    model: ExtensionLanguageModel,
    windows: list[PackedWindow],
    config: RunConfig,
    *,
    log_every: int = 20,
) -> list[dict[str, Any]]:
    set_deterministic(config.seed, config.torch_threads)
    model.freeze_base()
    model.train()
    parameters = model.trainable_adaptation_parameters()
    new_parameters = model.trainable_adaptation_parameters()
    for parameter in new_parameters:
        parameter.requires_grad_(True)
    backbone_parameters: list[torch.nn.Parameter] = []
    if config.train_backbone:
        for name, parameter in model.named_parameters():
            if name.startswith(("blocks.", "final_norm.", "position_embedding.")):
                parameter.requires_grad_(True)
                backbone_parameters.append(parameter)
    param_groups = [
        {
            "params": new_parameters,
            "lr": config.lr * config.new_row_lr_multiplier,
            "weight_decay": 0.0,
            "new_rows": True,
        }
    ]
    if backbone_parameters:
        param_groups.append(
            {
                "params": backbone_parameters,
                "lr": config.lr,
                "weight_decay": config.backbone_weight_decay,
                "new_rows": False,
            }
        )
    optimizer = torch.optim.AdamW(param_groups, betas=(0.9, 0.999))
    batches = [windows[index : index + config.batch_windows] for index in range(0, len(windows), config.batch_windows)]
    if not batches:
        raise RuntimeError("no training windows")

    def lr_at(step: int) -> float:
        if step < config.warmup_steps:
            return config.lr * (step + 1) / max(1, config.warmup_steps)
        progress = (step - config.warmup_steps) / max(1, config.max_steps - config.warmup_steps)
        return config.lr * 0.5 * (1.0 + math.cos(math.pi * min(1.0, progress)))

    logs: list[dict[str, Any]] = []
    for step in range(config.max_steps):
        batch_windows = batches[step % len(batches)]
        batch = collate_windows(batch_windows)
        base_lr = lr_at(step)
        for group in optimizer.param_groups:
            group["lr"] = base_lr * (config.new_row_lr_multiplier if group.get("new_rows") else 1.0)
        optimizer.zero_grad(set_to_none=True)
        logits = model(
            batch["input_ids"],
            position_ids=batch["position_ids"],
            segment_ids=batch["segment_ids"],
            valid_mask=batch["valid_mask"],
        )
        targets = batch["targets"]
        valid_tokens = int((targets != -100).sum().item())
        token_ce = F.cross_entropy(
            logits.reshape(-1, logits.shape[-1]),
            targets.reshape(-1),
            ignore_index=-100,
            reduction="none",
        ).reshape(targets.shape)
        valid_mask = targets != -100
        standard_loss = token_ce[valid_mask].mean()
        new_target_mask = valid_mask
        if model.new_output_weight is not None:
            new_target_mask = valid_mask & (targets >= model.new_id_offset)
        new_ce_mean = token_ce[new_target_mask].mean() if bool(new_target_mask.any()) else standard_loss.detach()
        loss = standard_loss + config.new_loss_weight * new_ce_mean
        loss.backward()
        if config.grad_clip > 0:
            all_parameters = [parameter for group in optimizer.param_groups for parameter in group["params"]]
            torch.nn.utils.clip_grad_norm_(all_parameters, config.grad_clip)
        optimizer.step()
        record = {
            "step": step,
            "loss": float(standard_loss.detach().item()),
            "objective_loss": float(loss.detach().item()),
            "new_token_ce": float(new_ce_mean.detach().item()),
            "token_sum": float(token_ce[valid_mask].sum().detach().item()),
            "valid_tokens": valid_tokens,
            "windows": len(batch_windows),
            "lr": lr_at(step),
        }
        logs.append(record)
        if log_every and (step % log_every == 0 or step == config.max_steps - 1):
            print(
                f"adapt step {step:04d} ce {record['loss']:.4f} new_ce {record['new_token_ce']:.4f} "
                f"tokens {valid_tokens} lr {record['lr']:.6f}",
                flush=True,
            )
    return logs


@dataclass
class PredictionRecord:
    pair_id: str
    entry_id: str
    window_id: str
    position: int
    gold_id: int
    pred_id: int
    correct: bool
    token_class: str
    word: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "pair_id": self.pair_id,
            "entry_id": self.entry_id,
            "window_id": self.window_id,
            "position": self.position,
            "gold_id": self.gold_id,
            "pred_id": self.pred_id,
            "correct": bool(self.correct),
            "token_class": self.token_class,
            "word": self.word,
        }


@torch.no_grad()
def evaluate_windows(
    model: ExtensionLanguageModel,
    windows: list[PackedWindow],
    tokenizer: FieldTokenizer,
    config: RunConfig,
    *,
    is_extended: bool = True,
) -> list[PredictionRecord]:
    model.eval()
    records: list[PredictionRecord] = []
    batch_size = max(1, config.eval_batch_entries)
    for start in range(0, len(windows), batch_size):
        batch_windows = windows[start : start + batch_size]
        batch = collate_windows(batch_windows)
        input_ids = batch["input_ids"]
        if not is_extended and model.new_output_weight is None:
            input_ids = input_ids.clone()
            input_ids[input_ids >= model.base_vocab_size] = tokenizer.unk_id
        logits = model(
            input_ids,
            position_ids=batch["position_ids"],
            segment_ids=batch["segment_ids"],
            valid_mask=batch["valid_mask"],
        )
        predictions = logits.argmax(dim=-1)
        for batch_index, window in enumerate(batch_windows):
            for segment in window.segments:
                for position in range(segment.start_in_window, segment.end_in_window):
                    gold_id = int(window.targets[position])
                    if gold_id == -100:
                        continue
                    token_class = tokenizer.token_class_for_id(gold_id)
                    if token_class in {"special", "pad"}:
                        continue
                    pred_id = int(predictions[batch_index, position].item())
                    word = (
                        tokenizer.id_to_new_word[gold_id].word
                        if gold_id >= tokenizer.new_id_offset and gold_id in tokenizer.id_to_new_word
                        else ""
                    )
                    records.append(
                        PredictionRecord(
                            pair_id=segment.pair_id,
                            entry_id=segment.entry_id,
                            window_id=window.window_id,
                            position=position,
                            gold_id=int(gold_id),
                            pred_id=pred_id,
                            correct=pred_id == int(gold_id),
                            token_class=token_class,
                            word=word,
                        )
                    )
    return records


def accuracy_summary(records: list[PredictionRecord]) -> dict[str, Any]:
    groups: dict[str, list[PredictionRecord]] = defaultdict(list)
    for record in records:
        groups[record.token_class].append(record)

    def summarize(items: list[PredictionRecord]) -> dict[str, int | float]:
        total = len(items)
        correct = sum(item.correct for item in items)
        return {"correct": correct, "total": total, "accuracy": correct / total if total else 0.0}

    result = {name: summarize(items) for name, items in sorted(groups.items())}
    result["all_content"] = summarize([item for item in records if item.token_class != "special"])
    new_items = [item for item in records if item.token_class == "new_word"]
    result["new_word"] = summarize(new_items)
    old_word_items = [item for item in records if item.token_class == "old_word"]
    result["old_word"] = summarize(old_word_items)
    old_all_items = [item for item in records if item.token_class in {"old_word", "old_char"}]
    result["old_all"] = summarize(old_all_items)
    return result


def capture_new_initial(model: ExtensionLanguageModel) -> tuple[torch.Tensor | None, torch.Tensor | None]:
    if model.new_input_embedding is None or model.new_output_weight is None:
        return None, None
    return model.new_input_embedding.weight.detach().clone(), model.new_output_weight.detach().clone()


def update_coverage_audit(
    tokenizer: FieldTokenizer,
    model: ExtensionLanguageModel,
    initial_new_input: torch.Tensor | None,
    initial_new_output: torch.Tensor | None,
    initial_base_state: dict[str, torch.Tensor],
    occurrence_counts: dict[str, int],
    total_tokens: int,
    config: RunConfig,
) -> dict[str, Any]:
    input_now = model.new_input_embedding.weight.detach().cpu()
    output_now = model.new_output_weight.detach().cpu()
    assert initial_new_input is not None and initial_new_output is not None
    input_delta = input_now - initial_new_input.cpu()
    output_delta = output_now - initial_new_output.cpu()

    word_reports: list[dict[str, Any]] = []
    all_coverages: list[float] = []
    for index, new_word in enumerate(tokenizer.new_words):
        in_ratio = float((input_delta[index].abs() > config.update_eps).float().mean().item())
        out_ratio = float((output_delta[index].abs() > config.update_eps).float().mean().item())
        combined = float((torch.cat([input_delta[index], output_delta[index]]).abs() > config.update_eps).float().mean().item())
        share = occurrence_counts.get(new_word.word, 0) / max(1, total_tokens)
        raw_product = float(new_word.frequency) * share
        required = min(1.0, 0.9 * raw_product)
        passed = combined + 1e-12 >= required and in_ratio + 1e-12 >= required and out_ratio + 1e-12 >= required
        word_reports.append(
            {
                "word": new_word.word,
                "form_class": new_word.form_class,
                "frequency_list": new_word.frequency,
                "train_occurrences": occurrence_counts.get(new_word.word, 0),
                "token_share": share,
                "frequency_share_product": raw_product,
                "required_coverage_ratio": required,
                "input_changed_ratio_gt_1e_6": in_ratio,
                "output_changed_ratio_gt_1e_6": out_ratio,
                "combined_changed_ratio_gt_1e_6": combined,
                "passes": bool(passed),
            }
        )
        all_coverages.append(combined)

    old_input_deltas = model.token_embedding.weight.detach().cpu() - initial_base_state["token_embedding.weight"].cpu()
    old_output_deltas = model.old_output_weight.detach().cpu() - initial_base_state["old_output_weight"].cpu()
    old_row_reports: list[dict[str, Any]] = []
    max_old_ratio = 0.0
    old_element_total = 0
    old_element_changed = 0
    for token_id in range(model.base_vocab_size):
        in_ratio = float((old_input_deltas[token_id].abs() > config.old_change_eps).float().mean().item())
        out_ratio = float((old_output_deltas[token_id].abs() > config.old_change_eps).float().mean().item())
        combined_ratio = float(
            (torch.cat([old_input_deltas[token_id], old_output_deltas[token_id]]).abs() > config.old_change_eps).float().mean().item()
        )
        max_old_ratio = max(max_old_ratio, in_ratio, out_ratio, combined_ratio)
        old_element_total += old_input_deltas.shape[1] * 2
        old_element_changed += int((old_input_deltas[token_id].abs() > config.old_change_eps).sum().item())
        old_element_changed += int((old_output_deltas[token_id].abs() > config.old_change_eps).sum().item())
        old_row_reports.append(
            {
                "token_id": token_id,
                "token": tokenizer._id_to_base_token(token_id),
                "input_changed_gt_0_05_ratio": in_ratio,
                "output_changed_gt_0_05_ratio": out_ratio,
                "combined_changed_gt_0_05_ratio": combined_ratio,
            }
        )
    overall_old_ratio = old_element_changed / max(1, old_element_total)
    new_pass = all(item["passes"] for item in word_reports)
    old_pass = max_old_ratio <= config.old_changed_ratio_max and overall_old_ratio <= config.old_changed_ratio_max
    return {
        "new_word_count": len(word_reports),
        "new_update_pass": bool(new_pass),
        "new_min_combined_coverage": min(all_coverages, default=0.0),
        "new_words": word_reports,
        "old_row_count": len(old_row_reports),
        "old_max_row_changed_ratio_gt_0_05": max_old_ratio,
        "old_overall_element_changed_ratio_gt_0_05": overall_old_ratio,
        "old_update_pass": bool(old_pass),
        "passes": bool(new_pass and old_pass),
        "old_rows": old_row_reports,
    }


def build_strata_report(
    tokenizer: FieldTokenizer,
    adapted_records: list[PredictionRecord],
    base_records: list[PredictionRecord],
    config: RunConfig,
) -> dict[str, Any]:
    word_by_text = {item.word: item for item in tokenizer.new_words}
    new_records = [record for record in adapted_records if record.token_class == "new_word"]
    per_word: dict[str, dict[str, Any]] = {}
    for record in new_records:
        bucket = per_word.setdefault(
            record.word,
            {"word": record.word, "correct": 0, "total": 0, "pair_ids": set(), "pair_count": 0},
        )
        bucket["correct"] += int(record.correct)
        bucket["total"] += 1
    word_reports = []
    for word, bucket in per_word.items():
        meta = word_by_text.get(word)
        pair_ids = set(meta.pair_ids) if meta else {record.pair_id for record in new_records if record.word == word}
        word_reports.append(
            {
                "word": word,
                "frequency_band": meta.frequency_band if meta else "unknown",
                "form_class": meta.form_class if meta else "unclassified",
                "syntactic_position": meta.syntactic_position if meta else "unspecified",
                "frequency_list": meta.frequency if meta else 0,
                "holdout_correct": bucket["correct"],
                "holdout_total": bucket["total"],
                "accuracy": bucket["correct"] / bucket["total"] if bucket["total"] else 0.0,
                "declared_pair_count": len(pair_ids),
            }
        )
    word_reports.sort(key=lambda item: (item["frequency_band"], item["form_class"], item["word"]))

    base_old_by_pair = defaultdict(list)
    adapted_old_by_pair = defaultdict(list)
    for record in base_records:
        if record.token_class in {"old_word", "old_char"}:
            base_old_by_pair[record.pair_id].append(record)
    for record in adapted_records:
        if record.token_class in {"old_word", "old_char"}:
            adapted_old_by_pair[record.pair_id].append(record)

    def old_retention_for_words(words: Iterable[str]) -> dict[str, Any]:
        pair_ids: set[str] = set()
        for word in words:
            meta = word_by_text.get(word)
            if meta is not None:
                pair_ids.update(meta.pair_ids)
        base_items = [record for pid in pair_ids for record in base_old_by_pair.get(pid, []) if record.token_class == "old_word"]
        adapted_items = [record for pid in pair_ids for record in adapted_old_by_pair.get(pid, []) if record.token_class == "old_word"]
        base_summary = accuracy_summary(base_items)["old_word"]
        adapted_summary = accuracy_summary(adapted_items)["old_word"]
        drop = float(base_summary["accuracy"]) - float(adapted_summary["accuracy"])
        return {
            "pair_count": len(pair_ids),
            "base_old_word_accuracy": base_summary["accuracy"],
            "adapted_old_word_accuracy": adapted_summary["accuracy"],
            "old_accuracy_drop": drop,
            "base_old_total": base_summary["total"],
            "adapted_old_total": adapted_summary["total"],
        }

    strata: dict[str, dict[str, dict[str, Any]]] = {"frequency_band": {}, "form_class": {}, "band_form": {}}
    dimensions = {
        "frequency_band": lambda meta: meta.frequency_band,
        "form_class": lambda meta: meta.form_class,
        "band_form": lambda meta: f"{meta.frequency_band}|{meta.form_class}",
    }
    for dimension, key_fn in dimensions.items():
        grouped: dict[str, list[NewWord]] = defaultdict(list)
        for meta in tokenizer.new_words:
            grouped[key_fn(meta)].append(meta)
        for key, words in sorted(grouped.items()):
            holdout_total = sum(item["holdout_total"] for item in word_reports if item["word"] in {word.word for word in words})
            holdout_correct = sum(item["holdout_correct"] for item in word_reports if item["word"] in {word.word for word in words})
            accuracy = holdout_correct / holdout_total if holdout_total else 0.0
            small = len(words) < config.small_stratum_min_words or holdout_total < config.small_stratum_min_targets
            strata[dimension][key] = {
                "key": key,
                "new_word_count": len(words),
                "new_holdout_targets": holdout_total,
                "new_holdout_correct": holdout_correct,
                "new_accuracy": accuracy,
                "small_sample": bool(small),
                "included_in_summary": bool(not small),
                "old_retention": old_retention_for_words([word.word for word in words]),
                "words": [word.word for word in sorted(words, key=lambda item: item.word)],
            }

    included_band = [item for item in strata["frequency_band"].values() if item["included_in_summary"]]
    summary_accuracy = (
        sum(item["new_holdout_correct"] for item in included_band)
        / max(1, sum(item["new_holdout_targets"] for item in included_band))
    )
    flagged = [item for dimension in strata.values() for item in dimension.values() if item["small_sample"]]
    return {
        "per_word": word_reports,
        "strata": strata,
        "included_stratum_new_accuracy": summary_accuracy,
        "flagged_small_strata": flagged,
        "note": "small strata have fewer than 20 distinct new words or fewer than 20 holdout new targets and are excluded from aggregate conclusions",
    }


def resource_compliance(elapsed_seconds: float, peak_rss_mib: float, config: RunConfig) -> dict[str, Any]:
    standard = elapsed_seconds <= config.time_limit_seconds and peak_rss_mib <= config.rss_limit_mib
    fast_memory = elapsed_seconds <= config.fast_time_limit_seconds and peak_rss_mib <= config.relaxed_rss_limit_mib
    low_memory = peak_rss_mib <= config.low_rss_limit_mib and elapsed_seconds <= config.low_time_limit_seconds
    combos = [
        {"name": "standard_11min_560mib", "time_limit_s": config.time_limit_seconds, "rss_limit_mib": config.rss_limit_mib,
         "time_ok": elapsed_seconds <= config.time_limit_seconds, "memory_ok": peak_rss_mib <= config.rss_limit_mib, "ok": standard},
        {"name": "fast_7min_720mib", "time_limit_s": config.fast_time_limit_seconds, "rss_limit_mib": config.relaxed_rss_limit_mib,
         "time_ok": elapsed_seconds <= config.fast_time_limit_seconds, "memory_ok": peak_rss_mib <= config.relaxed_rss_limit_mib, "ok": fast_memory},
        {"name": "low_memory_380mib_14min", "time_limit_s": config.low_time_limit_seconds, "rss_limit_mib": config.low_rss_limit_mib,
         "time_ok": elapsed_seconds <= config.low_time_limit_seconds, "memory_ok": peak_rss_mib <= config.low_rss_limit_mib, "ok": low_memory},
    ]
    return {
        "elapsed_seconds": elapsed_seconds,
        "peak_rss_mib": peak_rss_mib,
        "combos": combos,
        "resource_ok": any(combo["ok"] for combo in combos),
    }


@torch.no_grad()
def independent_segment_loss_sums(
    model: ExtensionLanguageModel,
    segments: list[Any],
    config: RunConfig,
    *,
    batch_size: int = 16,
) -> dict[str, float]:
    model.eval()
    pad_id = int(model.spec.pad_id)
    sums: dict[str, float] = {}
    for start in range(0, len(segments), batch_size):
        batch_segments = segments[start : start + batch_size]
        max_length = max(len(segment.ids) for segment in batch_segments)
        ids = torch.full((len(batch_segments), max_length), pad_id, dtype=torch.long)
        positions = torch.arange(max_length, dtype=torch.long).unsqueeze(0).expand(len(batch_segments), max_length)
        segment_ids = torch.zeros_like(ids)
        for index, segment in enumerate(batch_segments):
            ids[index, : len(segment.ids)] = torch.tensor(segment.ids, dtype=torch.long)
        valid_mask = ids != pad_id
        logits = model(ids, position_ids=positions, segment_ids=segment_ids, valid_mask=valid_mask)
        for index, segment in enumerate(batch_segments):
            length = len(segment.ids)
            target = torch.tensor(segment.ids[1:], dtype=torch.long)
            loss_sum = F.cross_entropy(
                logits[index, : length - 1, :].reshape(-1, logits.shape[-1]),
                target,
                reduction="sum",
            )
            sums[segment.segment_id] = float(loss_sum.item())
    return sums


@torch.no_grad()
def loss_attribution_audit_batched(
    model: ExtensionLanguageModel,
    windows: list[PackedWindow],
    tokenizer: FieldTokenizer,
    config: RunConfig,
) -> dict[str, Any]:
    model.eval()
    all_segments = [segment for window in windows for segment in window.segments]
    independent_sums = independent_segment_loss_sums(model, all_segments, config)

    window_logs: list[dict[str, Any]] = []
    attribution_errors = 0
    class_count_mismatches = 0
    windows_over_tol = 0
    unit_over_tol = 0
    global_class_counts: dict[str, int] = defaultdict(int)
    batch_size = max(1, config.eval_batch_entries)

    for batch_start in range(0, len(windows), batch_size):
        batch_windows = windows[batch_start : batch_start + batch_size]
        batch = collate_windows(batch_windows)
        logits = model(
            batch["input_ids"],
            position_ids=batch["position_ids"],
            segment_ids=batch["segment_ids"],
            valid_mask=batch["valid_mask"],
        )
        per_position = F.cross_entropy(
            logits.reshape(-1, logits.shape[-1]),
            batch["targets"].reshape(-1),
            ignore_index=-100,
            reduction="none",
        ).reshape(batch["targets"].shape)

        for batch_index, window in enumerate(batch_windows):
            packed_window_sum = 0.0
            independent_window_sum = 0.0
            max_unit_diff = 0.0
            for segment in window.segments:
                start = segment.start_in_window
                end = segment.end_in_window
                packed_sum = float(per_position[batch_index, start:end].sum().item())
                independent_sum = independent_sums[segment.segment_id]
                packed_window_sum += packed_sum
                independent_window_sum += independent_sum
                unit_diff = abs(packed_sum - independent_sum) / max(abs(independent_sum), 1e-12)
                max_unit_diff = max(max_unit_diff, unit_diff)
                if unit_diff > config.loss_rel_tol:
                    unit_over_tol += 1
                actual_targets = window.targets[start:end]
                if actual_targets != segment.ids[1:]:
                    attribution_errors += 1

            recomputed_counts: dict[str, int] = defaultdict(int)
            for segment in window.segments:
                for position in range(segment.start_in_window, segment.end_in_window):
                    gold_id = int(window.targets[position])
                    if gold_id == -100:
                        continue
                    token_class = tokenizer.token_class_for_id(gold_id)
                    if token_class in {"special", "pad"}:
                        continue
                    recomputed_counts[token_class] += 1
                    global_class_counts[token_class] += 1
            if dict(recomputed_counts) != window.class_counts:
                class_count_mismatches += 1

            window_rel_diff = abs(packed_window_sum - independent_window_sum) / max(abs(independent_window_sum), 1e-12)
            if window_rel_diff > config.loss_rel_tol:
                windows_over_tol += 1
            window_logs.append(
                {
                    "window_id": window.window_id,
                    "segments": len(window.segments),
                    "valid_target_tokens": window.valid_target_tokens,
                    "packed_loss_sum": packed_window_sum,
                    "independent_loss_sum": independent_window_sum,
                    "window_mean_loss": packed_window_sum / max(1, window.valid_target_tokens),
                    "independent_token_mean": independent_window_sum / max(1, window.valid_target_tokens),
                    "relative_diff": window_rel_diff,
                    "max_unit_relative_diff": max_unit_diff,
                    "class_counts": dict(window.class_counts),
                }
            )

    return {
        "window_count": len(windows),
        "windows_over_relative_tol": windows_over_tol,
        "unit_over_relative_tol_count": unit_over_tol,
        "attribution_errors": attribution_errors,
        "class_count_mismatch_windows": class_count_mismatches,
        "global_class_counts": dict(sorted(global_class_counts.items())),
        "relative_tol": config.loss_rel_tol,
        "passes": bool(windows_over_tol == 0 and attribution_errors == 0 and class_count_mismatches == 0),
        "windows": window_logs,
    }
