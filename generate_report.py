"""Generate deterministic reports, sample artifacts, and volatile timing telemetry."""

from __future__ import annotations

from pathlib import Path

from reporting import benchmark_timings, build_main_report, stability_sample_configs
from rope_spec import RopeConfig, write_json
from sample_generator import save_sample


ARTIFACT_DIR = Path("artifacts")


MAIN_CONFIG = RopeConfig(
    seed=20261208,
    batch_size=2,
    num_heads=5,
    sequence_length=1009,
    head_dim=64,
    block_positions=128,
    theta_base=10_000.0,
    position_offset=0.375,
    input_layout="F",
)


def main() -> int:
    ARTIFACT_DIR.mkdir(parents=True, exist_ok=True)
    report, q, k = build_main_report(MAIN_CONFIG)
    save_sample(MAIN_CONFIG, q, k, ARTIFACT_DIR)
    write_json(ARTIFACT_DIR / "main_report.json", report)
    write_json(ARTIFACT_DIR / "main_config.json", MAIN_CONFIG.to_dict())

    from fused_rope_reorder import RotaryTable, build_block_plan

    plan = build_block_plan(MAIN_CONFIG)
    table = RotaryTable(MAIN_CONFIG)
    timings = benchmark_timings(
        q,
        k,
        MAIN_CONFIG,
        plan,
        table,
        report["memory_accounting"],
        repetitions=5,
        warmups=1,
    )
    write_json(ARTIFACT_DIR / "timings.json", timings)
    write_json(
        ARTIFACT_DIR / "stability_configs.json",
        {name: config.to_dict() for name, config in stability_sample_configs()},
    )

    error = report["error_report"]
    print(f"deterministic report: {ARTIFACT_DIR / 'main_report.json'}")
    print(f"volatile timings:    {ARTIFACT_DIR / 'timings.json'}")
    print(f"all checks passed:   {report['passed']}")
    print(
        "query max error:     "
        f"{error['query']['max_abs_error']:.9g} "
        f"at {error['query']['max_error_location']}"
    )
    print(
        "key max error:       "
        f"{error['key']['max_abs_error']:.9g} "
        f"at {error['key']['max_error_location']}"
    )
    summary = timings["summary"]
    print(
        "measured median ns:  "
        f"fused={summary['fused_total_ns_median']:.0f}, "
        f"two-stage={summary['two_stage_total_ns_median']:.0f}, "
        f"delta={summary['time_difference_ns_median']:.0f}"
    )
    print(
        "logical bytes:       "
        f"fused={summary['fused_total_bytes']}, "
        f"two-stage={summary['two_stage_total_bytes']}, "
        f"saved={summary['bytes_saved']}"
    )
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
