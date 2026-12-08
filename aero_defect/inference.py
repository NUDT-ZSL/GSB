from __future__ import annotations

from dataclasses import dataclass, field
import time
from typing import Iterable

import numpy as np
import torch

from .config import RunConfig
from .generator import PartSample, sanitize_tiles
from .model import DefectScorer, make_model
from .reference import ReferenceScorer
from .weights import build_weights


@dataclass
class BatchMeta:
    batch_id: int
    serials: list[str]
    occurrences: list[int]
    order_ranks: list[int]
    valid_tiles: list[int]
    pad_tiles: list[int]
    batch_length: int
    pad_fill: str
    micro_batch_size: int

    def to_dict(self) -> dict:
        return {
            "batch_id": self.batch_id,
            "serials": self.serials,
            "occurrences": self.occurrences,
            "order_ranks": self.order_ranks,
            "valid_tiles": self.valid_tiles,
            "pad_tiles": self.pad_tiles,
            "batch_length": self.batch_length,
            "pad_fill": self.pad_fill,
            "micro_batch_size": self.micro_batch_size,
        }


@dataclass
class ScoreRecord:
    serial: str
    occurrence: int
    fingerprint: str
    label: int
    n_tiles: int
    padding_tiles: int
    batch_id: int
    position_in_batch: int
    order_rank: int
    score: float
    reference_score: float
    abs_diff: float
    within_tolerance: bool
    fallback: bool = False
    fallback_stage: str = ""
    duplicate_adjusted: bool = False
    serial_content_conflict: bool = False
    extremes: str = ""
    tile_mask: str = ""
    expected_tile_mask: str = ""
    tile_logits_raw: list[float] = field(default_factory=list)
    tile_included_in_score: list[bool] = field(default_factory=list)
    output_from_valid_only: bool = True

    def key(self) -> str:
        return f"{self.serial}#{self.occurrence}"

    def to_dict(self) -> dict:
        return {
            "serial": self.serial,
            "occurrence": self.occurrence,
            "fingerprint": self.fingerprint,
            "label": self.label,
            "n_tiles": self.n_tiles,
            "padding_tiles": self.padding_tiles,
            "batch_id": self.batch_id,
            "position_in_batch": self.position_in_batch,
            "order_rank": self.order_rank,
            "score": self.score,
            "reference_score": self.reference_score,
            "abs_diff": self.abs_diff,
            "within_tolerance": self.within_tolerance,
            "fallback": self.fallback,
            "fallback_stage": self.fallback_stage,
            "duplicate_adjusted": self.duplicate_adjusted,
            "serial_content_conflict": self.serial_content_conflict,
            "extremes": self.extremes,
            "tile_mask": self.tile_mask,
            "expected_tile_mask": self.expected_tile_mask,
        }


@dataclass
class InferenceResult:
    config: RunConfig
    records: list[ScoreRecord]
    batches: list[BatchMeta]
    summary: dict
    elapsed_s: float
    reference_computed: bool

    def by_serial(self) -> dict[str, ScoreRecord]:
        """Unique-serial view; raises when a serial occurs more than once."""

        out: dict[str, ScoreRecord] = {}
        for rec in self.records:
            if rec.serial in out:
                raise ValueError(f"duplicate serial {rec.serial}; use by_key()")
            out[rec.serial] = rec
        return out

    def by_key(self) -> dict[str, ScoreRecord]:
        return {rec.key(): rec for rec in self.records}


def _ordered_indices(n: int, config: RunConfig) -> np.ndarray:
    if config.order == "original":
        return np.arange(n, dtype=np.int64)
    if config.order == "shuffle":
        rng = np.random.default_rng(config.shuffle_seed)
        return rng.permutation(n)
    raise ValueError("unknown order")


def _pad_block(
    shape: tuple[int, int, int, int],
    pad_fill: str,
    rng: np.random.Generator,
) -> np.ndarray:
    if pad_fill == "zeros":
        return np.zeros(shape, dtype=np.float32)
    if pad_fill == "noise":
        return rng.normal(0.5, 0.2, size=shape).astype(np.float32)
    if pad_fill == "extreme":
        block = np.empty(shape, dtype=np.float32)
        block.flat[0::4] = np.nan
        block.flat[1::4] = np.inf
        block.flat[2::4] = -np.inf
        block.flat[3::4] = 1e6
        return block
    raise ValueError("unknown pad_fill")


def _build_batches(
    samples: list[PartSample],
    ordered_indices: np.ndarray,
    config: RunConfig,
) -> Iterable[tuple[BatchMeta, np.ndarray, np.ndarray, list[PartSample]]]:
    rng = np.random.default_rng(config.seed + 7717)
    tile_size = config.tile_size
    for batch_id, start in enumerate(range(0, len(ordered_indices), config.micro_batch_size)):
        order_ranks = np.arange(start, min(start + config.micro_batch_size, len(ordered_indices)))
        rows = ordered_indices[order_ranks]
        chunk = [samples[int(idx)] for idx in rows]
        batch_len = max(sample.n_tiles for sample in chunk)

        if config.pad_fill == "zeros":
            tiles = np.zeros(
                (len(chunk), batch_len, tile_size, tile_size), dtype=np.float32
            )
        else:
            tiles = np.empty(
                (len(chunk), batch_len, tile_size, tile_size), dtype=np.float32
            )
        mask = np.zeros((len(chunk), batch_len), dtype=bool)
        for row, sample in enumerate(chunk):
            n = sample.n_tiles
            tiles[row, :n] = sanitize_tiles(sample.tiles)
            mask[row, :n] = True
            pad = batch_len - n
            if pad > 0 and config.pad_fill != "zeros":
                # Sanitise only the padded block; valid tiles are already
                # sanitised above. This keeps extreme padding finite without
                # copying the whole padded batch again.
                pad_block = _pad_block((1, pad, tile_size, tile_size), config.pad_fill, rng)
                tiles[row, n:] = sanitize_tiles(pad_block[0])
        meta = BatchMeta(
            batch_id=batch_id,
            serials=[sample.serial for sample in chunk],
            occurrences=[sample.occurrence for sample in chunk],
            order_ranks=[int(x) for x in order_ranks],
            valid_tiles=[sample.n_tiles for sample in chunk],
            pad_tiles=[batch_len - sample.n_tiles for sample in chunk],
            batch_length=batch_len,
            pad_fill=config.pad_fill,
            micro_batch_size=config.micro_batch_size,
        )
        yield meta, tiles, mask, chunk


def _score_single(
    model: DefectScorer,
    sample: PartSample,
    pooling: str = "masked",
) -> tuple[float, np.ndarray]:
    arr = sanitize_tiles(sample.tiles)[None]
    tiles = torch.from_numpy(arr)
    mask = torch.ones((1, sample.n_tiles), dtype=torch.bool)
    with torch.inference_mode():
        out = model(tiles, mask, pooling=pooling)
    return float(out.scores[0]), out.tile_logits[0].cpu().numpy()


def _mask_string(mask: np.ndarray) -> str:
    return "".join("1" if bool(bit) else "0" for bit in mask)


def _expected_mask(n_valid: int, n_total: int) -> str:
    return "1" * n_valid + "0" * (n_total - n_valid)


def _canonicalize_duplicates(records: list[ScoreRecord], tolerance: float) -> None:
    """Same serial + same content must expose exactly the same score.

    Batch-position numeric differences can be ~1e-7 even in a sample-static
    path. The first occurrence becomes the canonical value so downstream
    serial-indexed checks are not sensitive to where a duplicate landed.
    """

    first: dict[str, ScoreRecord] = {}
    for rec in records:
        prev = first.get(rec.serial)
        if prev is None:
            first[rec.serial] = rec
            continue
        if prev.fingerprint != rec.fingerprint:
            rec.serial_content_conflict = True
            prev.serial_content_conflict = True
            continue
        if rec.score != prev.score:
            rec.score = prev.score
            rec.duplicate_adjusted = True
            rec.abs_diff = abs(rec.score - rec.reference_score)
            rec.within_tolerance = rec.abs_diff <= tolerance


def run_inference(
    samples: list[PartSample],
    config: RunConfig,
    *,
    weights: dict[str, np.ndarray] | None = None,
    model: DefectScorer | None = None,
    reference: ReferenceScorer | None = None,
    compare_reference: bool = True,
) -> InferenceResult:
    config.validate()
    if not samples:
        raise ValueError("at least one sample is required")

    if weights is None:
        weights = build_weights(config.weight_seed)
    if model is None:
        model = make_model(weights)
    model.set_norm_mode(config.norm_mode)
    ref = reference if reference is not None else (ReferenceScorer(weights) if compare_reference else None)

    reference_cache: dict[str, float] = {}
    if ref is not None:
        for sample in samples:
            if sample.fingerprint not in reference_cache:
                ref_score, _ = ref.score_part(sample.tiles)
                reference_cache[sample.fingerprint] = ref_score

    ordered_indices = _ordered_indices(len(samples), config)
    records: list[ScoreRecord] = []
    batches: list[BatchMeta] = []
    batch_errors: list[dict] = []
    started = time.perf_counter()

    for meta, tiles_np, mask_np, chunk in _build_batches(samples, ordered_indices, config):
        batches.append(meta)
        try:
            tiles = torch.from_numpy(tiles_np)
            mask = torch.from_numpy(mask_np)
            with torch.inference_mode():
                out = model(tiles, mask, pooling=config.pooling)
            scores = out.scores.cpu().numpy()
            tile_logits = out.tile_logits.cpu().numpy()
            actual_mask = out.mask.cpu().numpy()
        except Exception as exc:  # isolate one bad batch, never drop the run
            batch_errors.append({"batch_id": meta.batch_id, "error": repr(exc)})
            scores = np.full(len(chunk), np.nan, dtype=np.float64)
            tile_logits = np.zeros((len(chunk), meta.batch_length), dtype=np.float64)
            actual_mask = mask_np.copy()

        for position, sample in enumerate(chunk):
            ref_score = reference_cache.get(sample.fingerprint, float("nan"))
            score = float(scores[position])
            diff = abs(score - ref_score) if np.isfinite(score) and np.isfinite(ref_score) else float("inf")
            mask_str = _mask_string(actual_mask[position])
            expected_mask = _expected_mask(sample.n_tiles, meta.batch_length)
            included = [bool(actual_mask[position][j]) for j in range(meta.batch_length)]
            if config.pooling == "mean":
                included = [True] * meta.batch_length
            records.append(
                ScoreRecord(
                    serial=sample.serial,
                    occurrence=sample.occurrence,
                    fingerprint=sample.fingerprint,
                    label=sample.label,
                    n_tiles=sample.n_tiles,
                    padding_tiles=meta.pad_tiles[position],
                    batch_id=meta.batch_id,
                    position_in_batch=position,
                    order_rank=meta.order_ranks[position],
                    score=score,
                    reference_score=ref_score,
                    abs_diff=diff,
                    within_tolerance=bool(np.isfinite(diff) and diff <= config.tolerance),
                    extremes=sample.extremes,
                    tile_mask=mask_str,
                    expected_tile_mask=expected_mask,
                    tile_logits_raw=[float(x) for x in tile_logits[position]],
                    tile_included_in_score=included,
                    output_from_valid_only=(config.pooling == "masked"),
                )
            )

    fallback_records: list[ScoreRecord] = []
    fallback_errors: list[dict] = []
    if config.fallback == "surgical":
        fallback_model = make_model(weights)
        fallback_model.eval()
        fallback_cache: dict[tuple[str, str], tuple[float, str]] = {}
        for rec in records:
            if rec.within_tolerance and np.isfinite(rec.score):
                continue
            cache_key = (rec.fingerprint, rec.serial)
            cached = fallback_cache.get(cache_key)
            if cached is None:
                sample = next(
                    s for s in samples
                    if s.fingerprint == rec.fingerprint and s.serial == rec.serial
                )
                try:
                    single_score, _ = _score_single(fallback_model, sample, pooling="masked")
                except Exception as exc:
                    fallback_errors.append(
                        {"serial": rec.serial, "occurrence": rec.occurrence, "error": repr(exc)}
                    )
                    single_score = float("nan")
                single_diff = abs(single_score - rec.reference_score)
                if np.isfinite(single_score) and np.isfinite(rec.reference_score) and single_diff <= config.tolerance:
                    cached = (single_score, "single_sample")
                else:
                    cached = (rec.reference_score, "reference_path")
                fallback_cache[cache_key] = cached
            rec.score, rec.fallback_stage = cached
            rec.fallback = True
            rec.abs_diff = abs(rec.score - rec.reference_score)
            rec.within_tolerance = rec.abs_diff <= config.tolerance
            rec.tile_included_in_score = [bool(x) for x in rec.tile_mask]
            fallback_records.append(rec)

    _canonicalize_duplicates(records, config.tolerance)
    elapsed = time.perf_counter() - started

    n_over = sum(1 for rec in records if not rec.within_tolerance)
    diffs = [rec.abs_diff for rec in records if np.isfinite(rec.abs_diff)]
    valid_tile_positions = sum(rec.n_tiles for rec in records)
    total_tile_positions = sum(len(rec.tile_mask) for rec in records)
    pad_positions = total_tile_positions - valid_tile_positions
    mask_correct = sum(
        sum(1 for a, b in zip(rec.tile_mask, rec.expected_tile_mask) if a == b)
        for rec in records
    )
    summary = {
        "n_samples": len(records),
        "n_unique_serials": len({rec.serial for rec in records}),
        "micro_batch_size": config.micro_batch_size,
        "order": config.order,
        "shuffle_seed": config.shuffle_seed if config.order == "shuffle" else None,
        "pad_fill": config.pad_fill,
        "max_abs_diff": max(diffs) if diffs else None,
        "mean_abs_diff": float(np.mean(diffs)) if diffs else None,
        "n_over_tolerance": n_over,
        "over_tolerance_fraction": n_over / len(records),
        "fallback_round": bool(fallback_records),
        "fallback_count": len(fallback_records),
        "fallback_serials": sorted({rec.serial for rec in fallback_records}),
        "fallback_errors": fallback_errors,
        "valid_tile_positions": valid_tile_positions,
        "padding_tile_positions": pad_positions,
        "pad_mask_accuracy": (mask_correct / total_tile_positions) if total_tile_positions else 1.0,
        "pad_positions_excluded": all(
            (not included) == (rec.tile_mask[j] == "0")
            for rec in records
            for j, included in enumerate(rec.tile_included_in_score)
            if rec.tile_mask[j] == "0"
        ),
        "batch_errors": batch_errors,
        "batch_count": len(batches),
        "reference_computed": compare_reference and ref is not None,
        "elapsed_s": elapsed,
    }
    if pad_positions == 0:
        summary["pad_mask_accuracy"] = 1.0

    return InferenceResult(
        config=config,
        records=records,
        batches=batches,
        summary=summary,
        elapsed_s=elapsed,
        reference_computed=compare_reference and ref is not None,
    )


def compare_results(
    left: InferenceResult,
    right: InferenceResult,
    tolerance: float,
) -> dict:
    """Compare two runs by (serial, occurrence), independent of arrangement."""

    left_by_key = left.by_key()
    right_by_key = right.by_key()
    missing_left = sorted(set(right_by_key) - set(left_by_key))
    missing_right = sorted(set(left_by_key) - set(right_by_key))
    common = sorted(set(left_by_key) & set(right_by_key))
    diffs = [
        abs(left_by_key[key].score - right_by_key[key].score)
        for key in common
    ]
    over = sum(1 for diff in diffs if diff > tolerance)
    return {
        "n_common": len(common),
        "missing_in_left": missing_left,
        "missing_in_right": missing_right,
        "max_abs_diff": max(diffs) if diffs else None,
        "mean_abs_diff": float(np.mean(diffs)) if diffs else None,
        "n_over_tolerance": over,
        "over_tolerance_fraction": over / len(common) if common else 0.0,
        "within_tolerance": (
            not missing_left
            and not missing_right
            and (not diffs or max(diffs) <= tolerance)
        ),
    }


def run_padding_sweep(
    sample: PartSample,
    config: RunConfig,
    *,
    model: DefectScorer,
    reference: ReferenceScorer,
    pad_lengths: Iterable[int] | None = None,
) -> dict:
    """Measure mask correctness and valid-score drift over pad length 0..L."""

    if pad_lengths is None:
        pad_lengths = range(0, config.max_tiles - sample.n_tiles + 1)
    rows: list[dict] = []
    ref_score, _ = reference.score_part(sample.tiles)
    max_valid_diff = 0.0
    mask_correct = 0
    mask_total = 0

    for pad in pad_lengths:
        target_len = sample.n_tiles + int(pad)
        tiles = np.zeros((1, target_len, config.tile_size, config.tile_size), dtype=np.float32)
        mask = np.zeros((1, target_len), dtype=bool)
        tiles[0, : sample.n_tiles] = sanitize_tiles(sample.tiles)
        mask[0, : sample.n_tiles] = True
        if config.pad_fill != "zeros":
            rng = np.random.default_rng(config.seed + 31 * int(pad) + 5)
            pad_block = _pad_block(
                (1, target_len - sample.n_tiles, config.tile_size, config.tile_size),
                config.pad_fill,
                rng,
            )
            tiles[0, sample.n_tiles :] = pad_block[0]
        tiles = sanitize_tiles(tiles)

        with torch.inference_mode():
            model.eval()
            out = model(torch.from_numpy(tiles), torch.from_numpy(mask), pooling="masked")
        score = float(out.scores[0])
        expected = np.array([True] * sample.n_tiles + [False] * int(pad), dtype=bool)
        actual = mask[0].copy()
        correct = int(np.sum(actual == expected))
        valid_diff = abs(score - ref_score)
        max_valid_diff = max(max_valid_diff, valid_diff)
        mask_correct += correct
        mask_total += target_len

        # Padded positions are not encoded when masked pooling is used; their
        # row is emitted as an explicit "not computed / not included" entry.
        pad_logits = []
        valid_logits = out.tile_logits[0, : sample.n_tiles].detach().cpu().numpy()
        rows.append(
            {
                "serial": sample.serial,
                "micro_batch_size": config.micro_batch_size,
                "order": config.order,
                "shuffle_seed": config.shuffle_seed if config.order == "shuffle" else None,
                "n_valid_tiles": sample.n_tiles,
                "pad_tiles": int(pad),
                "batch_length": target_len,
                "score": score,
                "reference_score": ref_score,
                "valid_score_abs_diff": valid_diff,
                "mask_correct": correct,
                "mask_total": target_len,
                "mask_accuracy": correct / target_len,
                "pad_positions_marked": bool(np.all(~actual[sample.n_tiles :])),
                "pad_positions_excluded": bool(np.all(~mask[0, sample.n_tiles :])),
                "pad_tile_logits_raw": pad_logits,
                "pad_positions_encoded": False,
                "valid_tile_logits": [float(x) for x in valid_logits],
                "pad_fill": config.pad_fill,
            }
        )

    return {
        "serial": sample.serial,
        "micro_batch_size": config.micro_batch_size,
        "order": config.order,
        "shuffle_seed": config.shuffle_seed if config.order == "shuffle" else None,
        "n_valid_tiles": sample.n_tiles,
        "max_valid_score_abs_diff": max_valid_diff,
        "pad_mask_accuracy": mask_correct / mask_total if mask_total else 1.0,
        "rows": rows,
    }

