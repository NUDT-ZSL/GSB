from __future__ import annotations

import numpy as np

from .chunking import build_chunks, chunk_inventory
from .config import GeneratorConfig
from .generator import generate_samples, sample_summary
from .ledger import export_ledger
from .low_precision import low_precision_run
from .merging import merge_all, merge_chunk, shuffled_merge_signature
from .reference import naive_gather_scatter_add
from .reduction import reduction_from_merges
from .verification import (
    compare_gradients,
    compare_merge_counts,
    shuffle_order_invariance,
    verify_cross_chunk_isolation,
)


def shuffle_merge_invariance(chunks, seed: int) -> dict:
    rng = np.random.default_rng(seed)
    results = []
    all_stable = True
    for chunk in chunks:
        if chunk.element_count <= 1:
            continue
        baseline = merge_chunk(chunk)
        baseline_sig = [(e.index, e.count, tuple(sorted(e.positions))) for e in baseline.entries]
        shuffled_sig, _ = shuffled_merge_signature(chunk, rng)
        shuffled_sig = [(idx, count, tuple(sorted(positions))) for idx, count, positions in shuffled_sig]
        stable = baseline_sig == shuffled_sig
        all_stable = all_stable and stable
        results.append({"chunk_id": chunk.chunk_id, "stable": bool(stable)})
    return {"within_chunk_shuffle_stable": all_stable, "checked_chunks": results}


def run_pipeline(cfg: GeneratorConfig, out_dir: str) -> dict:
    samples = generate_samples(cfg)
    summary = sample_summary(samples, cfg)
    chunks = build_chunks(samples)
    inventory = chunk_inventory(chunks)
    merges = merge_all(chunks)

    fp32_table, partials, tree_ledger, tree_shape, participation = reduction_from_merges(
        chunks, merges, cfg.vocab_size, cfg.embed_dim
    )
    participation_str = {str(row): ids for row, ids in participation.items()}

    ref_table, reference_log, _ = naive_gather_scatter_add(samples, cfg.vocab_size, cfg.embed_dim)
    gradient_comparison = compare_gradients(fp32_table, ref_table)
    merge_comparison = compare_merge_counts(merges, samples)
    isolation = verify_cross_chunk_isolation(merges)
    shuffle = shuffle_order_invariance(
        samples, ref_table, cfg.vocab_size, cfg.embed_dim, cfg.shuffle_seed, cfg.num_shuffles
    )
    shuffle_merge = shuffle_merge_invariance(chunks, cfg.shuffle_seed ^ 0x5151)
    low = low_precision_run(partials, fp32_table, cfg.vocab_size, cfg.embed_dim)

    bundle = {
        "config": cfg.to_dict(),
        "sample_summary": summary,
        "chunk_inventory": inventory,
        "merges": merges,
        "fp32_table": fp32_table,
        "tree_ledger": tree_ledger,
        "tree_shape": tree_shape.to_record(),
        "participation": participation_str,
        "reference_log": reference_log,
        "gradient_comparison": gradient_comparison,
        "merge_comparison": merge_comparison,
        "isolation": isolation,
        "shuffle": shuffle,
        "shuffle_merge": shuffle_merge,
        "low_precision": low,
    }
    paths = export_ledger(out_dir, bundle)
    return {"bundle": bundle, "paths": paths}
