from __future__ import annotations

import gc
from typing import Any

from .config import RunConfig
from .data import Entry, build_windows, entry_segments
from .tokenizer import OOV_POLICY, FieldTokenizer


def audit_oov_consistency_light(
    entries: list[Entry],
    tokenizer: FieldTokenizer,
    config: RunConfig,
    *,
    pack_lengths: list[int] | None = None,
) -> dict[str, Any]:
    pack_lengths = pack_lengths or [config.pack_length, max(16, config.pack_length - 17), config.pack_length + 31]
    span_count = 0
    pair_has_oov: set[str] = set()
    for entry in entries:
        pair_has_oov.add(entry.pair_id)
        span_count += len(entry.tokenization.oov_spans)

    inconsistent = 0
    boundary_changed = 0
    checked_variants = 0
    multi_token_spans = 0

    expected_tokens = sum(len(entry.tokenization.ids) for entry in entries)
    for variant_index, pack_length in enumerate(pack_lengths):
        windows = build_windows(
            entries,
            tokenizer,
            pack_length,
            seed=config.seed + pack_length + variant_index,
        )
        checked_variants += 1
        packed_tokens = sum(
            len(segment.ids) - 2
            for window in windows
            for segment in window.segments
        )
        if packed_tokens != expected_tokens:
            inconsistent += 1
            boundary_changed += 1
        del windows
        gc.collect()

        for entry in entries:
            segments = entry_segments(
                entry,
                pack_length,
                tokenizer.bos_id,
                tokenizer.eos_id,
            )
            reconstructed: list[int] = []
            for segment in segments:
                reconstructed.extend(segment.ids[1:-1])
            if reconstructed != entry.tokenization.ids:
                inconsistent += 1
                boundary_changed += 1
            for span in entry.tokenization.oov_spans:
                if span.policy != OOV_POLICY:
                    inconsistent += 1
                if len(span.token_ids) > 1:
                    multi_token_spans += 1

    return {
        "policy": OOV_POLICY,
        "oov_fragment_count": span_count,
        "pairs_with_oov": len(pair_has_oov),
        "inconsistent_fragment_count": inconsistent,
        "boundary_truncation_changed_count": boundary_changed,
        "packing_variants_checked": checked_variants,
        "multi_token_oov_spans": multi_token_spans,
        "passes": bool(inconsistent == 0 and boundary_changed == 0),
    }

