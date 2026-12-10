"""业务要求 5：三倍规模下界限不放宽；资源基准做轻量子进程冒烟。"""

from elevator_audit.audit import run_gradient_matrix, run_output_matrix
from elevator_audit.benchmark import run_subprocess_benchmark


def test_scale3_alignment_uses_same_limits(cfg, scaled_reference, model):
    batch = scaled_reference["batch"]
    preds, grads = scaled_reference["preds"], scaled_reference["grads"]
    assert batch.batch_size == 30
    output_records = run_output_matrix(model, batch, preds, cfg)
    gradient_records = run_gradient_matrix(model, batch, grads, cfg)
    assert all(record["trusted"] for record in output_records)
    assert all(record["trusted"] for record in gradient_records)


def test_benchmark_reports_throughput_and_memory(cfg):
    result = run_subprocess_benchmark(
        cfg, scale=1, phase="inference", window_size=17,
        microbatch_rows=0, repeats=2)
    assert result["peak_rss_mib"] < cfg.memory_limit_mib
    assert result["throughput_sps"] >= cfg.min_throughput_sps
    assert result["valid_steps"] > 0
