"""Per-domain perplexity scoring and ranked anomaly candidate lists (req. 5)."""

from __future__ import annotations

import csv
import math
import os

import numpy as np

from .checkpoint import checkpoint_path, load_checkpoint
from .config import experiment_fingerprint
from .data_pipeline import encode_domain
from .model import TransformerLM, token_nll
from .optim import Adam
from .windowing import slice_windows


def _load_model(cfg: dict, experiment: dict, vocab: dict) -> TransformerLM:
    model = TransformerLM(cfg, len(vocab["itos"]), experiment["window"], cfg["seed"])
    optimizer = Adam(model.params(), cfg["train"]["learning_rate"],
                     cfg["train"]["adam_betas"], cfg["train"]["adam_eps"],
                     cfg["train"]["grad_clip"])
    path = checkpoint_path(cfg["paths"]["checkpoint_dir"], experiment["name"])
    load_checkpoint(path, model=model, optimizer=optimizer,
                    fingerprint=experiment_fingerprint(cfg, experiment))
    return model


def score_domains(cfg: dict, experiment: dict, prepared: dict, domains: list[str],
                  labels: dict) -> list[dict]:
    window = experiment["window"]
    k = cfg["scoring"]["k"]
    model = _load_model(cfg, experiment, prepared["vocab"])
    stoi = prepared["vocab"]["stoi"]

    rows = []
    for domain in domains:
        ids = encode_domain(domain, stoi)
        chunks = np.stack(slice_windows(ids, window))
        nll = token_nll(model, chunks, k=k)
        valid = ~np.isnan(nll)
        n_tokens = int(valid.sum())
        avg_token_loss = float(np.nanmean(nll))
        perplexity = math.exp(avg_token_loss)
        rows.append({
            "domain": domain,
            "label": labels.get(domain, {}).get("label", "?"),
            "window": window,
            "n_windows": int(chunks.shape[0]),
            "n_scored_tokens": n_tokens,
            "avg_token_loss": avg_token_loss,
            "perplexity": perplexity,
        })

    rows.sort(key=lambda row: (-row["perplexity"], row["domain"]))
    for rank, row in enumerate(rows, start=1):
        row["rank"] = rank
    return rows


def write_candidates(path: str, rows: list[dict]) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fields = ["rank", "domain", "label", "perplexity", "avg_token_loss",
              "window", "n_windows", "n_scored_tokens"]
    with open(path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            writer.writerow({field: (f"{row[field]:.6f}" if field in
                                     ("perplexity", "avg_token_loss") else row[field])
                             for field in fields})

