#!/usr/bin/env python3
"""Independent whole-block reference for the GSB profile ledger kernel.

From-scratch one-pass whole-file Python oracle used to verify the Rust
delivery kernel.  It reads the complete byte stream once, frames LF
delimited records plus one possible unterminated tail, applies the policy
adjudication and emits the same JSON schema as the kernel.  It also contains
the field comparator and the requirement-7 diff-list builder.
"""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from pathlib import Path
from typing import Any


CATEGORY_CODES = [
    "cross_block_incomplete",
    "duplicate_number",
    "invalid_weight",
    "layer_out_of_range",
    "invalid_flag",
]

CATEGORY_ZH = {
    "cross_block_incomplete": "跨块残缺",
    "duplicate_number": "重复编号",
    "invalid_weight": "权重非法",
    "layer_out_of_range": "层号越界",
    "invalid_flag": "有效标志非法",
}

INT_RE = re.compile(rb"[+-]?[0-9]+\Z")
DEC_RE = re.compile(rb"([+-]?)([0-9]+)(?:\.([0-9]+))?\Z")


def parse_policy(text: str) -> dict[str, Any]:
    policy: dict[str, Any] = {
        "layer_min": 1,
        "layer_max": 12,
        "weight_max_text": "10.000",
        "require_valid_flag": True,
        "duplicate_key": "layer_sample",
        "sampling_group_size": 3,
    }
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if key == "layer_min":
            policy["layer_min"] = int(value)
        elif key == "layer_max":
            policy["layer_max"] = int(value)
        elif key == "weight_max":
            policy["weight_max_text"] = value
        elif key == "require_valid_flag":
            policy["require_valid_flag"] = value in ("1", "true", "True")
        elif key == "duplicate_key":
            policy["duplicate_key"] = value
        elif key == "sampling_group_size":
            policy["sampling_group_size"] = int(value)
    return policy


def load_policy(path: str | Path) -> dict[str, Any]:
    return parse_policy(Path(path).read_text(encoding="utf-8"))


def parse_decimal(data: bytes):
    m = DEC_RE.match(data)
    if not m:
        return None
    sign = -1 if m.group(1) == b"-" else 1
    int_part = m.group(2) or b""
    frac = m.group(3) or b""
    digits = int_part + frac
    mant = int(digits) if digits else 0
    return (sign, mant, len(frac))


def decimal_cmp(a, b) -> int:
    sa, ma, ta = a
    sb, mb, tb = b
    if ta < tb:
        ma *= 10 ** (tb - ta)
        ta = tb
    elif tb < ta:
        mb *= 10 ** (ta - tb)
        tb = ta
    va = sa * ma
    vb = sb * mb
    return (va > vb) - (va < vb)


def sampling_layer(policy: dict[str, Any], repeat: int | None) -> str:
    group = max(1, int(policy["sampling_group_size"]))
    value = repeat if repeat is not None else 0
    bucket = 0 if value <= 0 else (value - 1) // group + 1
    return f"SL{bucket:02d}"


def frame_records(data: bytes) -> list[dict[str, Any]]:
    pieces: list[dict[str, Any]] = []
    start = 0
    idx = 0
    n = len(data)
    while idx < n:
        if data[idx] == 0x0A:
            pieces.append(
                {
                    "start": start,
                    "end": idx,
                    "newline_offset": idx,
                    "line": data[start:idx],
                    "terminated": True,
                }
            )
            idx += 1
            start = idx
        else:
            idx += 1
    if start < n:
        pieces.append(
            {
                "start": start,
                "end": n,
                "newline_offset": None,
                "line": data[start:n],
                "terminated": False,
            }
        )
    return pieces


def adjudicate_bytes(data: bytes, policy: dict[str, Any], include_tail: bool = True):
    weight_max = parse_decimal(policy["weight_max_text"].encode())
    seen_keys: dict[bytes, dict[str, int]] = {}
    decisions: list[dict[str, Any]] = []
    by_layer: Counter[str] = Counter()
    by_sl: Counter[str] = Counter()
    by_category: Counter[str] = Counter({c: 0 for c in CATEGORY_CODES})
    observed_layer: Counter[str] = Counter()
    accepted_keys: list[bytes] = []
    first_accept: dict[str, dict[str, Any]] = {}
    accepted = rejected = complete = tail = 0

    pieces = frame_records(data)
    if not include_tail:
        pieces = [p for p in pieces if p["terminated"]]
    for seq, piece in enumerate(pieces, start=1):
        line: bytes = piece["line"]
        fields = line.split(b"\t")
        f0 = fields[0] if len(fields) > 0 else b""
        f1 = fields[1] if len(fields) > 1 else b""
        f2 = fields[2] if len(fields) > 2 else b""
        f3 = fields[3] if len(fields) > 3 else b""
        f4 = fields[4] if len(fields) > 4 else b""

        layer_text = f0.decode("utf-8", errors="replace")
        sample = f1.decode("utf-8", errors="replace")
        weight_text = f3.decode("utf-8", errors="replace")
        flag_text = f4.decode("utf-8", errors="replace")
        observed_layer[layer_text] += 1

        layer = int(f0) if INT_RE.match(f0) else None
        layer_valid = layer is not None and policy["layer_min"] <= layer <= policy["layer_max"]
        weight_dec = parse_decimal(f3)
        weight_valid = (
            weight_dec is not None
            and weight_dec[1] != 0
            and weight_dec[0] > 0
            and decimal_cmp(weight_dec, weight_max) <= 0
        )
        repeat = int(f2) if INT_RE.match(f2) else None
        flag_ok = (not policy["require_valid_flag"]) or f4 == b"1"
        key = f0 + b"\x01" + f1

        category: str | None = None
        verdict = "accepted"
        owner = None
        sl: str | None = None

        if not piece["terminated"]:
            category = "cross_block_incomplete"
            verdict = "rejected"
            tail += 1
        elif not layer_valid:
            category = "layer_out_of_range"
            verdict = "rejected"
        elif not weight_valid:
            category = "invalid_weight"
            verdict = "rejected"
        elif not flag_ok:
            category = "invalid_flag"
            verdict = "rejected"
        elif key in seen_keys:
            category = "duplicate_number"
            verdict = "rejected"
            owner = seen_keys[key]
        else:
            sl = sampling_layer(policy, repeat)
            owner_info = {"seq": seq, "byte_start": piece["start"]}
            seen_keys[key] = owner_info
            accepted_keys.append(key)
            first_accept[key.decode("utf-8", errors="replace")] = {
                "seq": seq,
                "byte_start": piece["start"],
            }
            accepted += 1
            by_layer[str(layer)] += 1
            by_sl[sl] += 1

        if piece["terminated"]:
            complete += 1
        if verdict == "rejected":
            rejected += 1
            if category is not None:
                by_category[category] += 1

        decisions.append(
            {
                "seq": seq,
                "terminated": piece["terminated"],
                "verdict": verdict,
                "category": category,
                "category_code": category,
                "category_zh": CATEGORY_ZH.get(category) if category else None,
                "byte_start": piece["start"],
                "byte_end": piece["end"],
                "newline_offset": piece["newline_offset"],
                "layer_text": layer_text,
                "layer": layer,
                "sample": sample,
                "repeat": repeat,
                "weight_text": weight_text,
                "flag_text": flag_text,
                "sampling_layer": sl,
                "first_owner_seq": owner["seq"] if owner else None,
                "first_owner_byte_start": owner["byte_start"] if owner else None,
                "chunk_first": 0,
                "chunk_last": 0,
            }
        )

    account = {
        "tool": "gsb-reference-python",
        "input_bytes": len(data),
        "bytes_seen": len(data),
        "complete_records": complete,
        "tail_incomplete": tail,
        "accepted": accepted,
        "rejected": rejected,
        "accepted_by_layer": dict(sorted(by_layer.items(), key=lambda kv: int(kv[0]))),
        "accepted_by_sampling_layer": dict(sorted(by_sl.items())),
        "rejected_by_category": dict(by_category),
        "observed_layer_text": dict(sorted(observed_layer.items())),
        "accepted_sample_count": len(accepted_keys),
        "accepted_sample_keys": [k.decode("utf-8", errors="replace") for k in accepted_keys],
        "first_accept": first_accept,
    }
    return decisions, account


CONTRACT_FIELDS = [
    "seq",
    "terminated",
    "verdict",
    "category",
    "byte_start",
    "byte_end",
    "newline_offset",
    "layer_text",
    "layer",
    "sample",
    "repeat",
    "weight_text",
    "flag_text",
    "sampling_layer",
    "first_owner_seq",
    "first_owner_byte_start",
]


def load_jsonl(path: str | Path) -> list[dict[str, Any]]:
    rows = []
    with open(path, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def compare_decisions(kernel_rows, ref_rows, corpus, scheme):
    diffs: list[dict[str, Any]] = []
    if len(kernel_rows) != len(ref_rows):
        diffs.append(
            {
                "corpus": corpus,
                "scheme": scheme,
                "seq": None,
                "layer": None,
                "layer_text": None,
                "sample": None,
                "byte_start": None,
                "byte_end": None,
                "block_position": None,
                "field": "<row_count>",
                "direction": "value_mismatch",
                "kernel_value": len(kernel_rows),
                "reference_value": len(ref_rows),
            }
        )
    for k, r in zip(kernel_rows, ref_rows):
        block = None
        if k.get("chunk_first") is not None:
            block = {"chunk_first": k.get("chunk_first"), "chunk_last": k.get("chunk_last")}
        for field in CONTRACT_FIELDS:
            kv = k.get(field)
            rv = r.get(field)
            if kv != rv:
                diffs.append(
                    {
                        "corpus": corpus,
                        "scheme": scheme,
                        "seq": k.get("seq"),
                        "layer": k.get("layer"),
                        "layer_text": k.get("layer_text"),
                        "sample": k.get("sample"),
                        "byte_start": k.get("byte_start"),
                        "byte_end": k.get("byte_end"),
                        "block_position": block,
                        "field": field,
                        "direction": "value_mismatch",
                        "kernel_value": kv,
                        "reference_value": rv,
                    }
                )
    return diffs


def compare_accounts(kernel: dict[str, Any], ref: dict[str, Any]):
    diffs: list[dict[str, Any]] = []
    for field in [
        "input_bytes",
        "bytes_seen",
        "complete_records",
        "tail_incomplete",
        "accepted",
        "rejected",
        "accepted_sample_count",
    ]:
        if kernel.get(field) != ref.get(field):
            diffs.append(
                {"field": field, "kernel_value": kernel.get(field), "reference_value": ref.get(field)}
            )
    for field in [
        "accepted_by_layer",
        "accepted_by_sampling_layer",
        "rejected_by_category",
        "observed_layer_text",
    ]:
        k = kernel.get(field, {})
        r = ref.get(field, {})
        for key in sorted(set(k) | set(r), key=lambda x: str(x)):
            if k.get(key, 0) != r.get(key, 0):
                diffs.append(
                    {
                        "field": f"{field}.{key}",
                        "kernel_value": k.get(key, 0),
                        "reference_value": r.get(key, 0),
                    }
                )
    k_keys = kernel.get("accepted_sample_keys", [])
    r_keys = ref.get("accepted_sample_keys", [])
    if list(k_keys) != list(r_keys):
        kset, rset = set(k_keys), set(r_keys)
        diffs.append(
            {
                "field": "accepted_sample_keys_ordered",
                "kernel_value_count": len(k_keys),
                "reference_value_count": len(r_keys),
                "missing_in_kernel": sorted(rset - kset)[:20],
                "extra_in_kernel": sorted(kset - rset)[:20],
            }
        )
    k_owner = kernel.get("first_accept", {})
    r_owner = ref.get("first_accept", {})
    for key in sorted(set(k_owner) | set(r_owner)):
        if k_owner.get(key) != r_owner.get(key):
            diffs.append(
                {
                    "field": f"first_accept.{key!r}",
                    "kernel_value": k_owner.get(key),
                    "reference_value": r_owner.get(key),
                }
            )
    return diffs


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--input", required=True)
    ap.add_argument("--policy", required=True)
    ap.add_argument("--decisions-out", required=True)
    ap.add_argument("--account-out", required=True)
    args = ap.parse_args(argv)

    data = Path(args.input).read_bytes()
    policy = load_policy(args.policy)
    decisions, account = adjudicate_bytes(data, policy)
    Path(args.decisions_out).parent.mkdir(parents=True, exist_ok=True)
    with open(args.decisions_out, "w", encoding="utf-8") as fh:
        for row in decisions:
            fh.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
    Path(args.account_out).parent.mkdir(parents=True, exist_ok=True)
    with open(args.account_out, "w", encoding="utf-8") as fh:
        json.dump(account, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    print(
        json.dumps(
            {
                "ok": True,
                "reference": "python-whole-block",
                "input_bytes": len(data),
                "decisions": len(decisions),
                "accepted": account["accepted"],
                "rejected": account["rejected"],
                "tail_incomplete": account["tail_incomplete"],
                "categories": account["rejected_by_category"],
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
