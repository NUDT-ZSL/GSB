import numpy as np

from proofing_bench import config as cfg
from proofing_bench.clustering import _hungarian, evaluate_consistency
from proofing_bench.fusion import fuse_channels
from proofing_bench.thermal_features import align_timestamps, extract_thermal_channel
from proofing_bench.texture_features import extract_texture_channel


def _build_fusion(batches):
    channel_records = []
    alignment_records = []
    for batch in batches:
        arrays = batch["arrays"]
        meta = batch["meta"]
        texture = extract_texture_channel(
            arrays["texture_frames"] if meta["texture_present"] else None
        )
        thermal = extract_thermal_channel(
            arrays["thermal_frames"] if meta["thermal_present"] else None,
            arrays["ts_thermal"] if meta["thermal_present"] else None,
        )
        alignment = align_timestamps(
            arrays["ts_texture"] if meta["texture_present"] else None,
            arrays["ts_thermal"] if meta["thermal_present"] else None,
            cfg.DEFAULT_TIMESTAMP_TOL,
        )
        channel_records.append({
            "batch_id": meta["batch_id"], "texture": texture, "thermal": thermal,
        })
        alignment_records.append(alignment)
    return fuse_channels(channel_records, alignment_records)


def test_fused_dimensions_and_availability_flags(batches):
    fusion = _build_fusion(batches)
    assert fusion["fused"].shape == (len(batches), cfg.FUSION_DIM)
    flags = fusion["fused"][:, cfg.AVAIL_OFFSET:]
    assert set(np.unique(flags)).issubset({0.0, 1.0})


def test_weights_normalized_and_recorded(batches):
    fusion = _build_fusion(batches)
    for entry in fusion["ledger"]:
        if entry["texture_present"] and entry["thermal_present"]:
            total = entry["texture_weight"] + entry["thermal_weight"]
            assert abs(total - 1.0) < 1e-12
        assert entry["texture_reliability"] is None or 0.0 < entry["texture_reliability"] <= 1.0
        assert entry["thermal_reliability"] is None or 0.0 < entry["thermal_reliability"] <= 1.0


def test_reliability_positive_correlation(batches):
    fusion = _build_fusion(batches)

    def spearman(x_values, y_values):
        x_rank = np.argsort(np.argsort(x_values))
        y_rank = np.argsort(np.argsort(y_values))
        return np.corrcoef(x_rank, y_rank)[0, 1]

    texture_rows = [
        i for i, batch in enumerate(batches) if batch["meta"]["texture_present"]
    ]
    thermal_rows = [
        i for i, batch in enumerate(batches) if batch["meta"]["thermal_present"]
    ]
    texture_corr = spearman(
        [batches[i]["meta"]["true_texture_reliability"] for i in texture_rows],
        [fusion["ledger"][i]["texture_reliability"] for i in texture_rows],
    )
    thermal_corr = spearman(
        [batches[i]["meta"]["true_thermal_reliability"] for i in thermal_rows],
        [fusion["ledger"][i]["thermal_reliability"] for i in thermal_rows],
    )
    assert texture_corr > 0.5
    assert thermal_corr > 0.5


def test_hungarian_optimal():
    import itertools

    rng = np.random.default_rng(7)
    for size in range(2, 6):
        cost = rng.normal(size=(size, size))
        _, columns = _hungarian(cost)
        optimal = min(
            sum(cost[i, perm[i]] for i in range(size))
            for perm in itertools.permutations(range(size))
        )
        got = sum(cost[i, columns[i]] for i in range(size))
        assert abs(got - optimal) < 1e-9


def test_consistency_flags_only_contradictions(batches):
    fusion = _build_fusion(batches)
    reference_rows = [
        i for i, batch in enumerate(batches)
        if batch["meta"]["texture_present"]
        and batch["meta"]["thermal_present"]
        and not batch["meta"]["contradiction"]
        and not batch["meta"]["misaligned"]
    ]
    reference_stages = [
        cfg.STAGE_INDEX[batches[i]["meta"]["true_stage"]]
        for i in reference_rows
    ]
    consistency = evaluate_consistency(
        fusion,
        stage_reference=(reference_rows, reference_stages),
    )
    flagged = {
        batches[i]["meta"]["batch_id"]
        for i, flag in enumerate(consistency["disagreement"]) if flag
    }
    contradictions = {
        batch["meta"]["batch_id"]
        for batch in batches if batch["meta"]["contradiction"]
    }
    assert flagged == contradictions
    assert consistency["assignment_table"].shape == (
        len(batches), cfg.DEFAULT_N_ROUNDS,
    )
