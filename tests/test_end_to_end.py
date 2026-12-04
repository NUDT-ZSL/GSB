from pathlib import Path

from fusionlab.config import FusionConfig
from fusionlab.pipeline import run_pipeline


def test_full_pipeline_passes_acceptance(tmp_path: Path):
    config = FusionConfig(snapshots_root=str(tmp_path / "snapshots"))
    result = run_pipeline(config, verbose=False)

    assert result.passed, [c for c in result.acceptance["checks"] if not c["passed"]]
    assert result.acceptance["passed_count"] == result.acceptance["total_count"]

    run_dir = result.run_dir
    expected_files = [
        "manifest.json",
        "params.json",
        "pyramid_meta.json",
        "outputs/fused_base.png",
        "outputs/fused_base.npy",
        "outputs/overlay_combined.png",
        "outputs/overlay_deviations.png",
        "outputs/overlay_weight.png",
        "outputs/overview_comparison.png",
        "weights/weight_acoustic_smooth_l0.npy",
        "pyramid_fused/fused_rgb_detail_l0.npy",
        "pyramid_fused/fused_rgb_approx_top.npy",
        "reports/acceptance_report.json",
        "reports/metrics.json",
        "reports/pipeline_report.md",
        "reports/contribution_stats.csv",
        "reports/edge_offset_by_segment.csv",
        "reports/edge_deviation_list.csv",
        "reports/anomaly_retention.csv",
    ]
    for relative in expected_files:
        assert (run_dir / relative).exists(), relative

    anomaly = result.metrics["anomaly"]
    assert anomaly["all_regions_pass"]
    for region in anomaly["regions"]:
        assert region["retention_rate"] >= config.anomaly_min_retention

    assert result.metrics["contribution_max_err"] < 1e-12
    assert result.metrics["edge_smooth"]["mean_abs_offset_px"] <= config.edge_mean_tol_px
    assert result.metrics["edge_smooth"]["p95_abs_offset_px"] <= config.edge_p95_tol_px
    assert result.metrics["mask_cross_check"]["mask_deviation_count"] <= config.mask_far_edge_max
