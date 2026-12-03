"""Acceptance checks: determinism, resume equivalence, fingerprint guard,
anomaly-vs-normal perplexity separation and ranking stability."""

from __future__ import annotations

import copy
import json
import os
import tempfile

from .checkpoint import checkpoint_path, load_checkpoint
from .config import experiment_fingerprint
from .data_pipeline import read_labels
from .errors import ERR_FINGERPRINT_MISMATCH, PipelineError
from .metrics import summarize
from .model import TransformerLM
from .optim import Adam
from .scoring import score_domains
from .trainer import train


def _history_equal(a, b, tol):
    if len(a) != len(b):
        return False
    for pa, pb in zip(a, b):
        if abs(pa["train_loss"] - pb["train_loss"]) > tol:
            return False
        if abs(pa["val_loss"] - pb["val_loss"]) > tol:
            return False
    return True


def _reroute(cfg, root):
    cfg = copy.deepcopy(cfg)
    cfg["paths"]["checkpoint_dir"] = os.path.join(root, "checkpoints")
    cfg["paths"]["metric_dir"] = os.path.join(root, "metrics")
    return cfg


def run_verification(cfg, args) -> int:
    tol = args.tolerance
    prepared = _load_prepared(cfg)
    experiment = cfg["experiments"][0]
    labels = read_labels(cfg["paths"]["labels"])
    report = {"checks": [], "passed": True}

    def record(name, ok, detail):
        report["checks"].append({"name": name, "ok": bool(ok), "detail": detail})
        report["passed"] &= bool(ok)

    # 1. uninterrupted baseline already produced by the main pipeline
    baseline = train(cfg, experiment, prepared, resume=True)

    # 2. interrupted run: half epochs, then resume for the remaining epochs
    with tempfile.TemporaryDirectory(prefix="dns_verify_") as tmp:
        interrupted_cfg = _reroute(cfg, tmp)
        full_epochs = interrupted_cfg["train"]["epochs"]
        interrupted_cfg["train"]["epochs"] = full_epochs // 2
        first = train(interrupted_cfg, experiment, prepared, resume=False)
        interrupted_cfg["train"]["epochs"] = full_epochs
        resumed = train(interrupted_cfg, experiment, prepared, resume=True)
        record("resume_matches_uninterrupted",
               _history_equal(baseline["history"], resumed["history"], tol),
               f"compared {full_epochs} per-epoch losses with tol={tol}")

        # 3. fingerprint guard: altered config must be rejected
        # Tamper with a fingerprinted, shape-neutral hyperparameter so the
        # model can still be constructed but the fingerprint differs.
        tampered = copy.deepcopy(interrupted_cfg)
        tampered["train"]["learning_rate"] *= 10
        model = TransformerLM(tampered, len(prepared["vocab"]["itos"]),
                              experiment["window"], tampered["seed"])
        optimizer = Adam(model.params(), tampered["train"]["learning_rate"],
                         tampered["train"]["adam_betas"],
                         tampered["train"]["adam_eps"],
                         tampered["train"]["grad_clip"])
        result = load_checkpoint(
            checkpoint_path(interrupted_cfg["paths"]["checkpoint_dir"], experiment["name"]),
            model=model, optimizer=optimizer,
            fingerprint=experiment_fingerprint(tampered, experiment),
            raise_on_mismatch=False)
        rejected = isinstance(result, tuple) and isinstance(result[2], dict) \
            and result[2].get("code") == ERR_FINGERPRINT_MISMATCH
        record("fingerprint_guard_rejects", rejected,
               f"business error code {ERR_FINGERPRINT_MISMATCH}" if rejected else "no error raised")

    # 4. rerun scoring and compare ranks with the saved candidate list
    rows = score_domains(cfg, experiment, prepared, prepared["eval"], labels)
    saved_path = os.path.join(cfg["paths"]["metric_dir"],
                              f"candidates_{experiment['name']}.csv")
    saved_ranks = _read_ranks(saved_path)
    same_ranks = all(saved_ranks[row["domain"]] == row["rank"] for row in rows)
    record("rerun_ranking_identical", same_ranks, f"{len(rows)} domains re-ranked")

    # 5. anomaly perplexity must sit clearly above normal perplexity
    summary = summarize(rows)
    separated = (summary["mean_pp_gap"] > 1.0 and summary["auc"] >= 0.8)
    record("anomaly_pp_exceeds_normal", separated,
           f"mean gap={summary['mean_pp_gap']:.4f}, AUC={summary['auc']:.4f}, KS={summary['ks']:.4f}")

    out_path = os.path.join(cfg["paths"]["report_dir"], "verification.json")
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2, ensure_ascii=False)
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0 if report["passed"] else 40


def _load_prepared(cfg):
    from .data_pipeline import load_prepared
    return load_prepared(cfg["paths"]["prepared"])


def _read_ranks(path):
    import csv
    with open(path, "r", encoding="utf-8", newline="") as handle:
        return {row["domain"]: int(row["rank"]) for row in csv.DictReader(handle)}

