"""单轮复核编排：生成语料 -> 微批次训练 -> 顺序参考 -> 审计 -> 落盘。"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .audit import Verdict, audit_run
from .config import Config, TOLERANCES
from .corpus import Corpus, build_corpus
from .ledger import save_run
from .metrics import ResourceRecord, measure
from .reference import ReferenceRun, run_reference
from .trainer import TrainRun, run_microbatch_training


@dataclass
class RunArtifacts:
    cfg: Config
    corpus: Corpus
    run: TrainRun
    ref: ReferenceRun
    verdict: Verdict
    resource: ResourceRecord
    run_dir: Path


def execute(cfg: Config, run_dir: str | Path) -> RunArtifacts:
    with measure() as resource:
        corpus = build_corpus(cfg)
        run = run_microbatch_training(corpus)
        ref = run_reference(corpus)
        verdict = audit_run(cfg, corpus, run, ref)
        path = save_run(run_dir, cfg, corpus, run, ref, verdict)
    return RunArtifacts(
        cfg=cfg, corpus=corpus, run=run, ref=ref, verdict=verdict,
        resource=resource, run_dir=path,
    )


def evaluate_resources(
    time_ratio: float,
    max_rss_bytes: int,
    min_rss_bytes: int,
    verdict: Verdict,
) -> Verdict:
    """把要求 4 的资源界限并入当班裁决。"""
    rss_growth = max_rss_bytes - min_rss_bytes
    resource_pass = (
        time_ratio <= TOLERANCES["max_time_ratio"]
        and max_rss_bytes <= TOLERANCES["max_rss_bytes"]
        and rss_growth <= TOLERANCES["max_rss_growth"]
    )
    from .audit import AuditCheck

    verdict.checks.append(AuditCheck(
        "resource_budget",
        resource_pass,
        f"耗时比={time_ratio:.3f} 界限={TOLERANCES['max_time_ratio']} "
        f"峰值RSS={max_rss_bytes / 1024**2:.1f}MB 界限=3072MB "
        f"相对最小档增幅={rss_growth / 1024**2:.1f}MB 界限=400MB",
    ))
    verdict.deliverable = verdict.deliverable and resource_pass
    return verdict
