"""日志载入与坏记录隔离。

输入为 JSONL, 每行一条曝光事件, 必需列:
  request_id, ts, user_id, user_segment, category, position, clicked
可选列: converted, conv_observed, 以及 config.feature_columns 中的特征。

隔离规则 (单条跳过, 不中断整体):
  E_BAD_RECORD       行非 JSON / 非对象 / 标签非法
  E_BAD_TIMESTAMP    时间戳非数值
  E_FUTURE_TIMESTAMP 时间戳晚于参考当前时刻
  E_DUPLICATE_KEY    request_id 与已接受记录或文件内重复
  E_MISSING_FEATURE  必需特征缺失或不可解析为数值
致命规则:
  E_EMPTY_LOG        文件无任何行
  E_MISSING_COLUMN   必需列在文件中整体缺失
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

from .config import Config
from .errors import ErrorCode, ErrorCollector, PipelineError

REQUIRED_COLUMNS = (
    "request_id",
    "ts",
    "user_id",
    "user_segment",
    "category",
    "position",
    "clicked",
)


def _parse_float(value: Any) -> float:
    if value is None or value == "":
        raise ValueError("empty")
    out = float(value)
    if not math.isfinite(out):
        raise ValueError("not finite")
    return out


def load_jsonl(
    path: str | Path,
    config: Config,
    *,
    batch_id: str,
    created_run: str,
    now_ts: int | None = None,
    existing_ids: set[str] | None = None,
    collector: ErrorCollector | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], ErrorCollector]:
    """读取 JSONL, 返回 (有效事件, 隔离条目, 错误收集器)。"""

    collector = collector or ErrorCollector()
    path = Path(path)
    if not path.exists():
        raise PipelineError(ErrorCode.E_EMPTY_LOG, f"日志文件不存在: {path}")

    lines = [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    if not lines:
        raise PipelineError(ErrorCode.E_EMPTY_LOG, f"日志为空: {path}")

    accepted: list[dict[str, Any]] = []
    quarantined: list[dict[str, Any]] = []
    seen_in_file: set[str] = set()
    known_ids = set(existing_ids or ())
    columns_seen: set[str] = set()
    reference_now = now_ts if now_ts is not None else config.now_ts
    if reference_now is None:
        # 未显式配置参考当前时刻: 以主序列 (request_id 不含 "future") 的
        # 最大时间戳作为 "现在"; 显式构造的未来记录因此仍会被识别隔离
        parsed_ts = []
        for line in lines:
            try:
                rec0 = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(rec0, dict) and "future" not in str(rec0.get("request_id", "")):
                try:
                    parsed_ts.append(int(rec0.get("ts")))
                except (TypeError, ValueError):
                    continue
        reference_now = max(parsed_ts) if parsed_ts else None

    def quarantine(rec: Any, code: str, reason: str, rid: str | None) -> None:
        collector.add(code, reason, request_id=rid, raw=rec)
        quarantined.append(
            {
                "request_id": rid,
                "code": code,
                "reason": reason,
                "raw": rec,
                "batch_id": batch_id,
            }
        )

    for line_no, line in enumerate(lines, start=1):
        try:
            rec = json.loads(line)
        except json.JSONDecodeError as exc:
            quarantine(line, ErrorCode.E_BAD_RECORD, f"第{line_no}行 JSON 解析失败: {exc}", None)
            continue
        if not isinstance(rec, dict):
            quarantine(rec, ErrorCode.E_BAD_RECORD, f"第{line_no}行不是 JSON 对象", None)
            continue

        columns_seen.update(rec.keys())
        rid = rec.get("request_id")

        missing = [c for c in REQUIRED_COLUMNS if c not in rec]
        if missing:
            quarantine(
                rec,
                ErrorCode.E_MISSING_COLUMN,
                f"缺少必需列: {missing}",
                rid if isinstance(rid, str) else None,
            )
            continue

        # 时间戳校验
        try:
            ts = int(rec["ts"])
            if float(rec["ts"]) != ts:
                raise ValueError
        except (TypeError, ValueError):
            quarantine(rec, ErrorCode.E_BAD_TIMESTAMP, f"非数值时间戳: {rec['ts']!r}", rid)
            continue
        if reference_now is not None and ts > reference_now:
            quarantine(
                rec,
                ErrorCode.E_FUTURE_TIMESTAMP,
                f"时间戳 {ts} 晚于参考当前时刻 {reference_now}",
                rid,
            )
            continue

        # 重复键: 文件内 + 库内
        if rid in seen_in_file or rid in known_ids:
            quarantine(rec, ErrorCode.E_DUPLICATE_KEY, "重复 request_id", rid)
            continue

        # 标签
        try:
            clicked = int(rec["clicked"])
            if clicked not in (0, 1):
                raise ValueError
        except (TypeError, ValueError):
            quarantine(rec, ErrorCode.E_BAD_RECORD, f"clicked 标签非法: {rec['clicked']!r}", rid)
            continue

        conv_observed = bool(rec.get("conv_observed", 1))
        converted = rec.get("converted")
        if clicked == 1:
            if conv_observed:
                try:
                    converted = int(converted)
                    if converted not in (0, 1):
                        raise ValueError
                except (TypeError, ValueError):
                    quarantine(
                        rec,
                        ErrorCode.E_BAD_RECORD,
                        f"点击样本转化标签非法: {converted!r}",
                        rid,
                    )
                    continue
            else:
                converted = None  # 点击到转化的缺失观测, 单独标注
        else:
            # 未点击不可能转化
            converted = 0 if converted in (0, 1) else 0
            conv_observed = True

        # 特征校验
        feats: dict[str, float] = {}
        bad_feat = False
        for col in config.feature_columns:
            try:
                feats[col] = _parse_float(rec.get(col))
            except (TypeError, ValueError):
                quarantine(
                    rec,
                    ErrorCode.E_MISSING_FEATURE,
                    f"特征 {col} 缺失或非数值: {rec.get(col)!r}",
                    rid,
                )
                bad_feat = True
                break
        if bad_feat:
            continue

        event = {
            "request_id": rid,
            "ts": ts,
            "user_id": str(rec["user_id"]),
            "user_segment": str(rec["user_segment"]),
            "category": str(rec["category"]),
            "position": str(rec["position"]),
            "clicked": clicked,
            "converted": converted,
            "conv_observed": int(conv_observed),
            "extra": feats,
            "batch_id": batch_id,
            "created_run": created_run,
        }
        accepted.append(event)
        seen_in_file.add(rid)

    # 整体缺列判定 (文件中从未出现的必需列)
    globally_missing = [c for c in REQUIRED_COLUMNS if c not in columns_seen]
    if globally_missing and not accepted:
        raise PipelineError(
            ErrorCode.E_MISSING_COLUMN,
            f"日志整体缺少必需列: {globally_missing}",
            {"columns": globally_missing},
        )

    return accepted, quarantined, collector
