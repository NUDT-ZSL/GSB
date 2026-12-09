"""键序账目模型、重复键裁决、规范化比对与 JSONL 落盘。

整块参考解析器与增量内核都产出同一个 ``ParseResult`` 字典结构；
裁决策略集中在 :func:`adjudicate_object_keys` 一处声明，保证两条解析路径
对“保留/丢弃”的判定口径完全相同，差异只可能来自字节切分导致的解析偏差。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Iterable

from . import config


# 两条解析路径共享的错误文案，保证规范化结果逐字段一致
MSG_TRUNCATED_KEY = "input truncated in the middle of a key name at EOF"
MSG_TRUNCATED_EOF = "input truncated before the top-level object closed at EOF"


def depth_exceeded_message(top_start: int, violation_at: int, depth: int, limit: int) -> str:
    return (
        f"top-level object at byte {top_start} exceeds max nesting depth {limit}: "
        f"container at byte {violation_at} reaches depth {depth}"
    )


# ---------------------------------------------------------------------------
# 结果结构构造
# ---------------------------------------------------------------------------


def new_result() -> dict[str, Any]:
    return {"top": [], "objects": [], "errors": []}


def make_object_record(
    object_id: int,
    top_id: int,
    path: str,
    depth: int,
    start: int,
) -> dict[str, Any]:
    return {
        "object_id": object_id,
        "top_id": top_id,
        "path": path,
        "depth": depth,
        "start": start,
        "end": None,
        "keys": [],
    }


def make_key_occurrence(
    *,
    occ: int,
    name: str,
    token_start: int,
    token_end: int | None,
    content_start: int,
    content_end: int | None,
    complete: bool = True,
) -> dict[str, Any]:
    return {
        "occ": occ,
        "name": name,
        "complete": complete,
        "token_start": token_start,
        "token_end": token_end,
        "content_start": content_start,
        "content_end": content_end,
        "value_kind": None,
        "value": None,
        "number_text": None,
        "value_start": None,
        "value_end": None,
        "value_ref": None,
        "decision": "pending",
        "reason": "",
        "retained_occ": None,
    }


def make_top_outcome(
    *,
    seq: int,
    object_id: int | None,
    start: int,
    end: int | None,
    status: str,
    category: str | None = None,
) -> dict[str, Any]:
    return {
        "seq": seq,
        "object_id": object_id,
        "start": start,
        "end": end,
        "status": status,  # accepted | rejected | truncated
        "category": category,
    }


def make_error(
    *,
    category: str,
    start: int,
    end: int | None = None,
    top_start: int | None = None,
    violation_at: int | None = None,
    depth: int | None = None,
    limit: int | None = None,
    seq: int | None = None,
    message: str = "",
) -> dict[str, Any]:
    return {
        "category": category,
        "seq": seq,
        "start": start,
        "end": end,
        "top_start": top_start if top_start is not None else start,
        "violation_at": violation_at,
        "depth": depth,
        "limit": limit,
        "message": message,
    }


# ---------------------------------------------------------------------------
# 重复键裁决（唯一策略口径）
# ---------------------------------------------------------------------------


def adjudicate_object_keys(
    record: dict[str, Any],
    strategy: str = config.DUPLICATE_KEY_STRATEGY,
) -> list[dict[str, Any]]:
    """对一个对象记录内的键出现序列做重复键裁决，原地标注 decision 字段。

    返回被丢弃键的精简记录列表（供丢弃账目与策略依据使用）。
    判定键为**解码后键名**（转义还原 + UTF-8 还原后逐字符比较）。
    """
    keys = record["keys"]
    groups: dict[str, list[dict[str, Any]]] = {}
    for key in keys:
        if not key["complete"]:
            key["decision"] = "pending"
            key["reason"] = "incomplete_key_at_eof"
            continue
        groups.setdefault(key["name"], []).append(key)

    dropped: list[dict[str, Any]] = []
    for name, occurrences in groups.items():
        if len(occurrences) == 1:
            only = occurrences[0]
            only["decision"] = "retained"
            only["reason"] = "unique_key"
            only["retained_occ"] = only["occ"]
            continue
        if strategy == "last_wins":
            winner = occurrences[-1]
            losers = occurrences[:-1]
        elif strategy == "first_wins":
            winner = occurrences[0]
            losers = occurrences[1:]
        else:  # pragma: no cover - 配置错误时快速失败
            raise ValueError(f"unknown duplicate-key strategy: {strategy}")
        winner["decision"] = "retained"
        winner["reason"] = (
            f"duplicate_key:{strategy}:{'final' if strategy == 'last_wins' else 'first'}"
            f"_occurrence_occ{winner['occ']}"
        )
        winner["retained_occ"] = winner["occ"]
        for loser in losers:
            loser["decision"] = "dropped"
            loser["reason"] = (
                f"duplicate_key:{strategy}:superseded_by_occ{winner['occ']}"
            )
            loser["retained_occ"] = winner["occ"]
            dropped.append(
                {
                    "object_id": record["object_id"],
                    "path": record["path"],
                    "object_start": record["start"],
                    "object_end": record["end"],
                    "key_name": name,
                    "dropped_occ": loser["occ"],
                    "retained_occ": winner["occ"],
                    "key_token_start": loser["token_start"],
                    "key_token_end": loser["token_end"],
                    "key_content_start": loser["content_start"],
                    "key_content_end": loser["content_end"],
                    "strategy": strategy,
                    "reason": loser["reason"],
                }
            )
    return dropped


def adjudicate_result(result: dict[str, Any], strategy: str | None = None) -> list[dict[str, Any]]:
    dropped: list[dict[str, Any]] = []
    for record in result["objects"]:
        dropped.extend(adjudicate_object_keys(record, strategy or config.DUPLICATE_KEY_STRATEGY))
    return dropped


# ---------------------------------------------------------------------------
# 规范化与差异比较
# ---------------------------------------------------------------------------


def canonicalize(result: dict[str, Any]) -> dict[str, Any]:
    """返回可直接 JSON 序列化、顺序确定的规范结构（比较与落盘共用）。"""
    return {
        "top": [
            {
                "seq": t["seq"],
                "object_id": t["object_id"],
                "start": t["start"],
                "end": t["end"],
                "status": t["status"],
                "category": t["category"],
            }
            for t in result["top"]
        ],
        "objects": sorted(
            (
                {
                    "object_id": o["object_id"],
                    "top_id": o["top_id"],
                    "path": o["path"],
                    "depth": o["depth"],
                    "start": o["start"],
                    "end": o["end"],
                    "keys": [dict(k) for k in o["keys"]],
                }
                for o in result["objects"]
            ),
            key=lambda o: o["object_id"],
        ),
        "errors": [dict(e) for e in result["errors"]],
    }


def diff_canonical(expected: Any, actual: Any, path: str = "$", limit: int = 100) -> list[dict[str, str]]:
    """逐项深度比较，返回差异列表（路径 + 期望值 + 实际值）。"""
    diffs: list[dict[str, str]] = []

    def _short(value: Any) -> str:
        text = json.dumps(value, ensure_ascii=False, sort_keys=True)
        return text if len(text) <= 160 else text[:157] + "..."

    def walk(exp: Any, act: Any, p: str) -> None:
        if len(diffs) >= limit:
            return
        if type(exp) is not type(act) and not (
            isinstance(exp, (int, float)) and isinstance(act, (int, float))
        ):
            diffs.append({"path": p, "expected": _short(exp), "actual": _short(act)})
            return
        if isinstance(exp, dict):
            if set(exp) != set(act):
                diffs.append(
                    {
                        "path": p,
                        "expected": f"keys={sorted(exp)}",
                        "actual": f"keys={sorted(act)}",
                    }
                )
                return
            for key in exp:
                walk(exp[key], act[key], f"{p}.{key}")
        elif isinstance(exp, list):
            if len(exp) != len(act):
                diffs.append(
                    {"path": p, "expected": f"list_len={len(exp)}", "actual": f"list_len={len(act)}"}
                )
                return
            for index, (e, a) in enumerate(zip(exp, act)):
                walk(e, a, f"{p}[{index}]")
        else:
            if exp != act:
                diffs.append({"path": p, "expected": _short(exp), "actual": _short(act)})

    walk(expected, actual, "$")
    return diffs


def compare_results(reference: dict[str, Any], candidate: dict[str, Any]) -> list[dict[str, str]]:
    return diff_canonical(canonicalize(reference), canonicalize(candidate))


def account_counts(result: dict[str, Any]) -> dict[str, int]:
    key_total = sum(len(o["keys"]) for o in result["objects"])
    dropped = sum(1 for o in result["objects"] for k in o["keys"] if k["decision"] == "dropped")
    retained = sum(1 for o in result["objects"] for k in o["keys"] if k["decision"] == "retained")
    pending = sum(1 for o in result["objects"] for k in o["keys"] if k["decision"] == "pending")
    return {
        "top_candidates": len(result["top"]),
        "top_accepted": sum(1 for t in result["top"] if t["status"] == "accepted"),
        "top_rejected": sum(1 for t in result["top"] if t["status"] == "rejected"),
        "top_truncated": sum(1 for t in result["top"] if t["status"] == "truncated"),
        "objects": len(result["objects"]),
        "keys": key_total,
        "retained_keys": retained,
        "dropped_keys": dropped,
        "pending_keys": pending,
        "errors": len(result["errors"]),
    }


# ---------------------------------------------------------------------------
# JSONL 落盘与分析员账目展开
# ---------------------------------------------------------------------------


def write_jsonl(path: Any, rows: Iterable[dict[str, Any]]) -> int:
    path = str(path)
    count = 0
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")))
            handle.write("\n")
            count += 1
    return count


def read_jsonl(path: Any) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with open(path, "r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def _top_index(result: dict[str, Any]) -> dict[int, dict[str, Any]]:
    return {t["object_id"]: t for t in result["top"] if t["object_id"] is not None}


def key_ledger_rows(result: dict[str, Any], *, batch: str, scheme: str) -> list[dict[str, Any]]:
    """把结果展开为分析员可读的逐键账目行（每行一个键出现）。"""
    tops = _top_index(result)
    rows: list[dict[str, Any]] = []
    for obj in sorted(result["objects"], key=lambda o: o["object_id"]):
        top = tops.get(obj["top_id"], {})
        for key in obj["keys"]:
            rows.append(
                {
                    "batch": batch,
                    "scheme": scheme,
                    "strategy": config.DUPLICATE_KEY_STRATEGY,
                    "top_seq": top.get("seq"),
                    "top_start": top.get("start"),
                    "top_end": top.get("end"),
                    "top_status": top.get("status"),
                    "object_id": obj["object_id"],
                    "object_path": obj["path"],
                    "object_depth": obj["depth"],
                    "object_start": obj["start"],
                    "object_end": obj["end"],
                    "key_occurrence": key["occ"],
                    "key_name": key["name"],
                    "key_complete": key["complete"],
                    "key_token_start": key["token_start"],
                    "key_token_end": key["token_end"],
                    "key_content_start": key["content_start"],
                    "key_content_end": key["content_end"],
                    "value_kind": key["value_kind"],
                    "value": key["value"],
                    "number_text": key["number_text"],
                    "value_start": key["value_start"],
                    "value_end": key["value_end"],
                    "value_ref": key["value_ref"],
                    "decision": key["decision"],
                    "decision_reason": key["reason"],
                    "retained_occurrence": key["retained_occ"],
                }
            )
    return rows


def object_ledger_rows(result: dict[str, Any], *, batch: str, scheme: str) -> list[dict[str, Any]]:
    tops = _top_index(result)
    rows = []
    for obj in sorted(result["objects"], key=lambda o: o["object_id"]):
        top = tops.get(obj["top_id"], {})
        rows.append(
            {
                "batch": batch,
                "scheme": scheme,
                "object_id": obj["object_id"],
                "top_id": obj["top_id"],
                "top_seq": top.get("seq"),
                "top_status": top.get("status"),
                "path": obj["path"],
                "depth": obj["depth"],
                "start": obj["start"],
                "end": obj["end"],
                "key_count": len(obj["keys"]),
                "dropped_key_count": sum(1 for k in obj["keys"] if k["decision"] == "dropped"),
            }
        )
    return rows


def drop_record_rows(result: dict[str, Any], *, batch: str, scheme: str) -> list[dict[str, Any]]:
    rows = []
    tops = _top_index(result)
    for obj in sorted(result["objects"], key=lambda o: o["object_id"]):
        top = tops.get(obj["top_id"], {})
        for key in obj["keys"]:
            if key["decision"] != "dropped":
                continue
            rows.append(
                {
                    "batch": batch,
                    "scheme": scheme,
                    "strategy": config.DUPLICATE_KEY_STRATEGY,
                    "policy_basis": config.STRATEGY_BASIS,
                    "top_seq": top.get("seq"),
                    "top_start": top.get("start"),
                    "top_end": top.get("end"),
                    "object_id": obj["object_id"],
                    "object_path": obj["path"],
                    "object_start": obj["start"],
                    "object_end": obj["end"],
                    "key_name": key["name"],
                    "dropped_occurrence": key["occ"],
                    "retained_occurrence": key["retained_occ"],
                    "dropped_key_token_start": key["token_start"],
                    "dropped_key_token_end": key["token_end"],
                    "dropped_key_content_start": key["content_start"],
                    "dropped_key_content_end": key["content_end"],
                    "decision_reason": key["reason"],
                }
            )
    return rows


def error_record_rows(result: dict[str, Any], *, batch: str, scheme: str) -> list[dict[str, Any]]:
    return [{"batch": batch, "scheme": scheme, **error} for error in result["errors"]]


@dataclass
class ParseOutcome:
    result: dict[str, Any]
    elapsed_seconds: float = 0.0
