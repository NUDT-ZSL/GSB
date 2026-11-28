"""确定性交易流水生成器与查询请求生成器。

全部随机过程都基于 :class:`random.Random` 与固定整数种子，相同配置必然
产生字节级一致的记录与查询，保证编码、索引与验收结果可重复。
"""

from __future__ import annotations

import random
from typing import Any, Optional

from .errors import KernelError, ERR_EMPTY_RECORDS
from .model import COLUMN_ORDER, parse_iso_ms

DAY_MS = 24 * 60 * 60 * 1000


def _weighted_choice(rng: random.Random, values: list[int], weights: list[int] | None) -> int:
    if not weights:
        return rng.choice(values)
    total = sum(weights)
    roll = rng.randrange(total)
    upto = 0
    for value, weight in zip(values, weights):
        upto += weight
        if roll < upto:
            return value
    return values[-1]


def _amount(rng: random.Random, spec: dict[str, Any]) -> int:
    buckets = spec.get("concentrated")
    if buckets and rng.random() < 0.9:
        bucket = _weighted_choice(rng, list(range(len(buckets))), [b["weight"] for b in buckets])
        chosen = buckets[bucket]
        return rng.randint(chosen["low"], chosen["high"])
    return rng.randint(spec["min"], spec["max"])


def generate_records(cfg: dict[str, Any]) -> list[dict[str, Optional[int]]]:
    """按固定种子生成交易流水，并按受理时间升序排列。"""
    gen_cfg = cfg["generator"]
    seed = int(gen_cfg["seed"])
    total = int(gen_cfg["total_records"])
    if total <= 0:
        raise KernelError(ERR_EMPTY_RECORDS)
    schema = gen_cfg["schema"]
    start_ms = parse_iso_ms(gen_cfg["time_start"])
    end_ms = parse_iso_ms(gen_cfg["time_end"])
    if end_ms <= start_ms:
        raise KernelError(ERR_EMPTY_RECORDS, "time_end 必须晚于 time_start")

    rng = random.Random(seed)
    id_spec = schema["txn_id"]
    id_span = id_spec["max"] - id_spec["min"] + 1
    if id_span < total:
        raise KernelError(ERR_EMPTY_RECORDS, "txn_id 值域不足以保证交易编号唯一")
    txn_ids = rng.sample(range(id_spec["min"], id_spec["max"] + 1), total)

    time_span = end_ms - start_ms
    accept_times = sorted(start_ms + rng.randrange(time_span) for _ in range(total))

    merchant_spec = schema["merchant_id"]
    type_values = list(schema["txn_type"]["values"])
    status_values = list(schema["status_code"]["values"])
    null_fractions = dict(gen_cfg.get("null_injection", {}))

    records: list[dict[str, Optional[int]]] = []
    for idx in range(total):
        accept_time = accept_times[idx]
        term_spec = schema["terminal_id"]
        term_null_prob = float(
            null_fractions.get("terminal_id", term_spec.get("null_fraction", 0.0))
        )
        terminal_id = None if rng.random() < term_null_prob else rng.randint(
            term_spec["min"], term_spec["max"]
        )
        day_offset = (accept_time - start_ms) // DAY_MS
        row = {
            "txn_id": txn_ids[idx],
            "merchant_id": _weighted_choice(
                rng,
                list(merchant_spec["values"]),
                merchant_spec.get("duplicate_weight"),
            ),
            "accept_time_ms": accept_time,
            "amount_cent": _amount(rng, schema["amount_cent"]),
            "txn_type": rng.choice(type_values),
            "status_code": rng.choice(status_values),
            "terminal_id": terminal_id,
            "clearing_batch": int(schema["clearing_batch"]["base"]) + day_offset,
        }
        records.append({col: row[col] for col in COLUMN_ORDER})
    return records


def _p(column: str, op: str, **value: Any) -> dict[str, Any]:
    item = {"column": column, "op": op}
    item.update(value)
    return item


def generate_queries(
    cfg: dict[str, Any], records: list[dict[str, Optional[int]]]
) -> dict[str, list[dict[str, Any]]]:
    """生成确定性的合法查询集与越界非法查询集。"""
    qcfg = cfg["query"]
    gen_cfg = cfg["generator"]
    seed = int(gen_cfg["seed"])
    rng = random.Random(seed + 777)
    schema = gen_cfg["schema"]
    start_ms = parse_iso_ms(gen_cfg["time_start"])
    end_ms = parse_iso_ms(gen_cfg["time_end"])
    amount_spec = schema["amount_cent"]
    merchants = list(schema["merchant_id"]["values"])
    statuses = list(schema["status_code"]["values"])
    types = list(schema["txn_type"]["values"])

    sample_merchant = records[rng.randrange(len(records))]["merchant_id"]
    sample_txn = records[rng.randrange(len(records))]["txn_id"]

    valid: list[dict[str, Any]] = []
    valid.append({"query_id": "Q01_merchant_eq", "predicates": [
        _p("merchant_id", "eq", value=sample_merchant)]})
    valid.append({"query_id": "Q02_merchant_in", "predicates": [
        _p("merchant_id", "in", values=merchants[:3])]})
    window_low = start_ms + (end_ms - start_ms) // 3
    window_high = start_ms + 2 * (end_ms - start_ms) // 3
    valid.append({"query_id": "Q03_time_between", "predicates": [
        _p("accept_time_ms", "between", low=window_low, high=window_high)]})
    valid.append({"query_id": "Q04_amount_gte", "predicates": [
        _p("amount_cent", "gte", value=amount_spec["concentrated"][1]["low"])]})
    valid.append({"query_id": "Q05_status_eq", "predicates": [
        _p("status_code", "eq", value=rng.choice(statuses))]})
    valid.append({"query_id": "Q06_type_eq", "predicates": [
        _p("txn_type", "eq", value=rng.choice(types))]})
    valid.append({"query_id": "Q07_combined", "predicates": [
        _p("merchant_id", "eq", value=rng.choice(merchants)),
        _p("amount_cent", "between", low=5000, high=60000),
        _p("status_code", "eq", value=rng.choice(statuses)),
    ]})
    valid.append({"query_id": "Q08_terminal_null", "predicates": [
        _p("terminal_id", "is_null")]})
    valid.append({"query_id": "Q09_terminal_not_null", "predicates": [
        _p("terminal_id", "is_not_null")]})
    # 合法但值不存在：必须稳定返回空结果且不能误判块存在。
    valid.append({"query_id": "Q10_absent_merchant", "predicates": [
        _p("merchant_id", "eq", value=9999)]})
    narrow = amount_spec["concentrated"][0]
    valid.append({"query_id": "Q11_amount_narrow", "predicates": [
        _p("amount_cent", "between", low=narrow["low"], high=narrow["low"] + 99)]})
    valid.append({"query_id": "Q12_txn_id_eq", "predicates": [
        _p("txn_id", "eq", value=sample_txn)]})
    valid = valid[: int(qcfg["valid_query_count"])]

    invalid: list[dict[str, Any]] = [
        {"query_id": "B01_unknown_column", "predicates": [
            _p("card_no", "eq", value=1)]},
        {"query_id": "B02_bad_operator", "predicates": [
            _p("status_code", "regex", value=1)]},
        {"query_id": "B03_amount_negative", "predicates": [
            _p("amount_cent", "gte", value=-1)]},
        {"query_id": "B04_time_reversed", "predicates": [
            _p("accept_time_ms", "between", low=end_ms, high=start_ms)]},
        {"query_id": "B05_non_integer", "predicates": [
            _p("merchant_id", "eq", value="M1001")]},
    ]
    invalid = invalid[: int(qcfg["invalid_query_count"])]
    return {"valid": valid, "invalid": invalid}
