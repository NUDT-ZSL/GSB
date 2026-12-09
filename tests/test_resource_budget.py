"""要求 4 的资源界限（用中等规模快速验证测量管线与判定逻辑，
20 万页全量压测由 `python -m aging_trainer.cli scale` 执行）。"""

from aging_trainer.audit import AuditCheck, audit_run
from aging_trainer.config import TOLERANCES
from aging_trainer.corpus import build_corpus
from aging_trainer.config import Config
from aging_trainer.metrics import measure
from aging_trainer.reference import run_reference
from aging_trainer.runner import evaluate_resources
from aging_trainer.trainer import run_microbatch_training


def test_resource_budget_passes_within_limits():
    cfg = Config("res", seed=2026, n_pages=4000, microbatch_size=16,
                 accum_pages=32, delivery="duplicate_heavy",
                 duplicate_fraction=0.2)
    corpus = build_corpus(cfg)
    with measure() as ref_res:
        ref = run_reference(corpus)
    with measure() as micro_res:
        run = run_microbatch_training(corpus)
    verdict = audit_run(cfg, corpus, run, ref)
    evaluate_resources(
        micro_res.elapsed_seconds / ref_res.elapsed_seconds,
        micro_res.peak_rss_bytes,
        micro_res.peak_rss_bytes,
        verdict,
    )
    resource_check = next(c for c in verdict.checks
                          if c.name == "resource_budget")
    assert resource_check.passed is True
    assert micro_res.peak_rss_bytes < TOLERANCES["max_rss_bytes"]
    assert verdict.deliverable is True


def test_resource_budget_flags_violation():
    cfg = Config("resfail", seed=1, n_pages=200)
    corpus = build_corpus(cfg)
    ref = run_reference(corpus)
    run = run_microbatch_training(corpus)
    verdict = audit_run(cfg, corpus, run, ref)
    # 注入越界：耗时比超 1.8、内存超 3GB、增幅超 400MB。
    evaluate_resources(
        2.5, TOLERANCES["max_rss_bytes"] + 1,
        TOLERANCES["max_rss_growth"] + 1, verdict,
    )
    resource_check = next(c for c in verdict.checks
                          if c.name == "resource_budget")
    assert isinstance(resource_check, AuditCheck)
    assert resource_check.passed is False
    assert verdict.deliverable is False
