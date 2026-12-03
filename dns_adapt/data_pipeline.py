"""Query-log parsing, feature statistics, vocabulary and sample filtering.

Implements requirement 1:
  * extract domains from local query-log text;
  * character-level vocabulary over the legal charset;
  * per-domain length / charset feature statistics;
  * explicit discard reasons and counts (illegal char, OOV, malformed).
"""

from __future__ import annotations

import csv
import json
import os
from collections import Counter

import numpy as np

from .errors import ERR_DATA, PipelineError
from .rng import seed_state

PAD, BOS, EOS = "<pad>", "<bos>", "<eos>"
SPECIAL_TOKENS = [PAD, BOS, EOS]
PAD_ID, BOS_ID, EOS_ID = 0, 1, 2


def read_query_log(path: str) -> list[str]:
    if not os.path.exists(path):
        raise PipelineError(ERR_DATA, f"query log not found: {path}")
    domains: list[str] = []
    malformed = 0
    with open(path, "r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            parts = line.split()
            if len(parts) < 4 or parts[2] != "A":
                malformed += 1
                continue
            domains.append(parts[3])
    return domains, malformed


def read_labels(path: str) -> dict[str, dict[str, str]]:
    table: dict[str, dict[str, str]] = {}
    with open(path, "r", encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            table[row["domain"]] = {"label": row["label"], "pool": row["pool"]}
    return table


def charset_features(domain: str) -> dict:
    return {
        "length": len(domain),
        "n_alpha": sum(ch.isalpha() for ch in domain),
        "n_digit": sum(ch.isdigit() for ch in domain),
        "n_dot": domain.count("."),
        "n_hyphen": domain.count("-"),
        "unique_chars": len(set(domain)),
        "digit_ratio": round(sum(ch.isdigit() for ch in domain) / max(len(domain), 1), 4),
    }


def build_vocabulary(domains: list[str], vocab_chars: str, min_freq: int) -> dict:
    counter = Counter()
    for domain in domains:
        counter.update(ch for ch in domain if ch in set(vocab_chars))
    chars = sorted(ch for ch, freq in counter.items() if freq >= min_freq)
    itos = SPECIAL_TOKENS + chars
    stoi = {tok: idx for idx, tok in enumerate(itos)}
    return {"itos": itos, "stoi": stoi}


def prepare(cfg: dict) -> dict:
    gen_cfg = cfg["generator"]
    data_cfg = cfg["data"]
    legal = set(gen_cfg["legal_chars"])

    raw_domains, malformed = read_query_log(cfg["paths"]["query_log"])
    labels = read_labels(cfg["paths"]["labels"])

    drop_counter = Counter()
    drop_examples: dict[str, list[str]] = {}
    features_rows = []
    accepted_log: list[str] = []

    def record_drop(reason: str, domain: str) -> None:
        drop_counter[reason] += 1
        drop_examples.setdefault(reason, [])
        if len(drop_examples[reason]) < 5:
            drop_examples[reason].append(domain)

    seen = set()
    for domain in raw_domains:
        if domain in seen:
            record_drop("duplicate", domain)
            continue
        seen.add(domain)
        if len(domain) > data_cfg["max_domain_len"]:
            record_drop("too_long", domain)
            continue
        illegal = sorted({ch for ch in domain if ch not in legal})
        if illegal:
            record_drop("illegal_character", domain)
            continue
        features_rows.append({"domain": domain, **charset_features(domain),
                              "label": labels.get(domain, {}).get("label", "?")})
        accepted_log.append(domain)

    vocab_chars = data_cfg.get("vocab_chars", gen_cfg["legal_chars"])
    vocab = build_vocabulary(accepted_log, vocab_chars, data_cfg["vocab_min_freq"])

    in_vocab_domains, oov_domains = [], []
    for domain in accepted_log:
        if all(ch in vocab["stoi"] for ch in domain):
            in_vocab_domains.append(domain)
        else:
            oov_domains.append(domain)
            record_drop("out_of_vocabulary", domain)
    drop_counter["malformed_line"] += malformed
    drop_examples["malformed_line"] = []

    rng = seed_state(cfg["seed"], "split")
    by_label: dict[str, list[str]] = {"normal": [], "anomaly": []}
    for domain in in_vocab_domains:
        label = labels.get(domain, {}).get("label")
        if label in by_label:
            by_label[label].append(domain)

    splits = {"train": [], "val": [], "test": []}
    ratios = data_cfg["split"]
    for label, group in by_label.items():
        group = sorted(group)
        rng.shuffle(group)
        n = len(group)
        n_train = int(round(n * ratios["train"]))
        n_val = int(round(n * ratios["val"]))
        splits["train"].extend(group[:n_train])
        splits["val"].extend(group[n_train:n_train + n_val])
        splits["test"].extend(group[n_train + n_val:])
    for key in splits:
        rng.shuffle(splits[key])

    eval_domains = sorted(d for d, meta in labels.items()
                          if meta["pool"] == "eval"
                          and all(ch in vocab["stoi"] for ch in d))

    _write_features(cfg["paths"]["features"], features_rows)
    drop_report = {
        "total_raw_lines": len(raw_domains) + malformed,
        "accepted_unique": len(in_vocab_domains),
        "drop_counts": dict(drop_counter),
        "drop_examples": drop_examples,
        "vocab_size": len(vocab["itos"]),
        "split_sizes": {key: len(value) for key, value in splits.items()},
        "eval_size": len(eval_domains),
    }
    with open(cfg["paths"]["drop_report"], "w", encoding="utf-8") as handle:
        json.dump(drop_report, handle, indent=2, ensure_ascii=False)

    payload = {
        "itos": np.asarray(vocab["itos"], dtype=object),
        "train": np.asarray(splits["train"], dtype=object),
        "val": np.asarray(splits["val"], dtype=object),
        "test": np.asarray(splits["test"], dtype=object),
        "eval": np.asarray(eval_domains, dtype=object),
    }
    os.makedirs(os.path.dirname(cfg["paths"]["prepared"]), exist_ok=True)
    np.savez(cfg["paths"]["prepared"], **payload)
    return drop_report


def _write_features(path: str, rows: list[dict]) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fields = ["domain", "length", "n_alpha", "n_digit", "n_dot",
              "n_hyphen", "unique_chars", "digit_ratio", "label"]
    with open(path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def load_prepared(path: str) -> dict:
    if not os.path.exists(path):
        raise PipelineError(ERR_DATA, f"prepared data not found: {path}")
    blob = np.load(path, allow_pickle=True)
    vocab = {"itos": [str(tok) for tok in blob["itos"]]}
    vocab["stoi"] = {tok: idx for idx, tok in enumerate(vocab["itos"])}
    data = {
        "vocab": vocab,
        "train": [str(d) for d in blob["train"]],
        "val": [str(d) for d in blob["val"]],
        "test": [str(d) for d in blob["test"]],
        "eval": [str(d) for d in blob["eval"]],
    }
    return data


def encode_domain(domain: str, stoi: dict[str, int]) -> list[int]:
    return [BOS_ID] + [stoi[ch] for ch in domain] + [EOS_ID]

