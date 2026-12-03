"""Offline synthetic DNS query-log generator (requirement 6).

All randomness flows from a master-seeded ``RandomState``; regenerating with
the same config produces byte-identical query logs and label files.

Domain families:
  * normal  - templated enterprise hostnames (mail.acme.com, vpn-hq.acme.cn ...)
  * anomaly - random alphanumeric concatenations with no word structure
  * illegal - legal-looking names containing chars outside the legal charset
  * oov     - legal names that contain characters deliberately excluded from
              the learned vocabulary (kept only to exercise OOV discarding)
"""

from __future__ import annotations

import csv
import os

from .rng import seed_state


def _rand_word(rng, words):
    return words[rng.randint(len(words))]


def _normal_domain(rng, gen_cfg: dict) -> str:
    prefixes = gen_cfg["normal_prefixes"]
    orgs = gen_cfg["org_words"]
    regions = gen_cfg["region_words"]
    tlds = gen_cfg["tlds"]
    org = _rand_word(rng, orgs)
    tld = _rand_word(rng, tlds)
    style = rng.randint(5)
    if style == 0:
        return f"{_rand_word(rng, prefixes)}.{org}{tld}"
    if style == 1:
        return f"{_rand_word(rng, prefixes)}-{_rand_word(rng, regions)}.{org}{tld}"
    if style == 2:
        return f"{_rand_word(rng, prefixes)}.{_rand_word(rng, regions)}.{org}{tld}"
    if style == 3:
        return f"{org}-{_rand_word(rng, regions)}{tld}"
    return f"{_rand_word(rng, prefixes)}.{org}.{_rand_word(rng, regions)}{tld}"


def _anomaly_domain(rng, gen_cfg: dict) -> str:
    length = rng.randint(gen_cfg["anomaly_min_len"], gen_cfg["anomaly_max_len"] + 1)
    alphabet = gen_cfg.get("anomaly_alphabet", "abcdefghijklmnopqrstuvwxyz0123456789")
    body = "".join(alphabet[rng.randint(len(alphabet))] for _ in range(length))
    tld = _rand_word(rng, gen_cfg["anomaly_tlds"])
    if tld:
        return body + tld
    return body


def _illegal_domain(rng, gen_cfg: dict) -> str:
    base = _normal_domain(rng, gen_cfg)
    bad = gen_cfg["illegal_chars"][rng.randint(len(gen_cfg["illegal_chars"]))]
    pos = rng.randint(1, len(base))
    return base[:pos] + bad + base[pos:]


def _oov_domain(rng, gen_cfg: dict) -> str:
    base = _normal_domain(rng, gen_cfg)
    bad = gen_cfg["oov_chars"][rng.randint(len(gen_cfg["oov_chars"]))]
    pos = rng.randint(1, len(base))
    return base[:pos] + bad + base[pos:]


def generate(cfg: dict) -> dict:
    seed = cfg["seed"]
    gen_cfg = cfg["generator"]
    rng = seed_state(seed, "generator")

    n_log = gen_cfg["n_log_domains"]
    n_normal = int(round(n_log * gen_cfg["normal_fraction"]))
    n_anomaly = n_log - n_normal

    log_rows: list[tuple[str, str]] = []
    for _ in range(n_normal):
        log_rows.append((_normal_domain(rng, gen_cfg), "normal"))
    for _ in range(n_anomaly):
        log_rows.append((_anomaly_domain(rng, gen_cfg), "anomaly"))
    for _ in range(gen_cfg["n_illegal_lines"]):
        log_rows.append((_illegal_domain(rng, gen_cfg), "illegal"))
    for _ in range(gen_cfg["n_oov_lines"]):
        log_rows.append((_oov_domain(rng, gen_cfg), "oov"))
    rng.shuffle(log_rows)

    eval_rows: list[tuple[str, str]] = []
    for _ in range(gen_cfg["n_eval_normal"]):
        eval_rows.append((_normal_domain(rng, gen_cfg), "normal"))
    for _ in range(gen_cfg["n_eval_anomaly"]):
        eval_rows.append((_anomaly_domain(rng, gen_cfg), "anomaly"))

    query_log_path = cfg["paths"]["query_log"]
    labels_path = cfg["paths"]["labels"]
    os.makedirs(os.path.dirname(query_log_path), exist_ok=True)

    with open(query_log_path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write("# synthetic offline DNS query log (seed fixed, no real data)\n")
        for index, (domain, _label) in enumerate(log_rows):
            ts = f"2026-12-04T00:{index % 60:02d}:{(index * 7) % 60:02d}Z"
            client = f"10.0.{(index // 254) % 254}.{index % 254 + 1}"
            handle.write(f"{ts} {client} A {domain}\n")

    with open(labels_path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["domain", "label", "pool"])
        for domain, label in log_rows:
            writer.writerow([domain, label, "log"])
        for domain, label in eval_rows:
            writer.writerow([domain, label, "eval"])

    counts = {"normal": n_normal, "anomaly": n_anomaly,
              "illegal": gen_cfg["n_illegal_lines"], "oov": gen_cfg["n_oov_lines"],
              "eval_normal": gen_cfg["n_eval_normal"],
              "eval_anomaly": gen_cfg["n_eval_anomaly"]}
    return {"query_log": query_log_path, "labels": labels_path, "counts": counts}

