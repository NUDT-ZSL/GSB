"""按请求时间戳升序的时间序列切分。

切分边界落在唯一时间戳之间: 训练段最大时间戳严格小于校准段最小时间戳,
校准段最大时间戳严格小于评估段最小时间戳, 因此不存在
"训练样本时间戳晚于校准集最大时间" 的泄漏。
同一 request_id 天然只有一条事件, 同时间戳的不同请求整体进入同一段。
"""

from __future__ import annotations

from dataclasses import dataclass

from .config import Config
from .errors import ErrorCode, PipelineError


@dataclass
class SplitResult:
    train: list[dict]
    calib: list[dict]
    eval_: list[dict]
    meta: dict


def time_split(events: list[dict], config: Config) -> SplitResult:
    if not events:
        raise PipelineError(ErrorCode.E_EMPTY_LOG, "无有效事件可切分")

    ordered = sorted(events, key=lambda e: (e["ts"], e["request_id"]))
    unique_ts = sorted({e["ts"] for e in ordered})
    n_ts = len(unique_ts)
    if n_ts < 3:
        raise PipelineError(
            ErrorCode.E_SPLIT_TOO_SMALL,
            f"唯一时间戳仅 {n_ts} 个, 无法切出训练/校准/评估三段",
        )

    # 以唯一时间戳数量计算边界, 保证三段都非空
    n_train = max(1, int(round(n_ts * config.train_ratio)))
    n_calib = max(1, int(round(n_ts * config.calib_ratio)))
    if n_train + n_calib >= n_ts:
        n_calib = max(1, n_ts - n_train - 1)
    if n_train + n_calib >= n_ts:  # pragma: no cover - 极小数据兜底
        raise PipelineError(ErrorCode.E_SPLIT_TOO_SMALL, "时间戳不足以支撑三段切分")

    train_ts = set(unique_ts[:n_train])
    calib_ts = set(unique_ts[n_train : n_train + n_calib])
    eval_ts = set(unique_ts[n_train + n_calib :])

    train = [e for e in ordered if e["ts"] in train_ts]
    calib = [e for e in ordered if e["ts"] in calib_ts]
    eval_ = [e for e in ordered if e["ts"] in eval_ts]

    if not (train and calib and eval_):
        raise PipelineError(ErrorCode.E_SPLIT_TOO_SMALL, "切分后存在空段")

    # 泄漏断言: 训练段时间戳不得晚于校准段最大时间戳
    assert max(train_ts) < min(calib_ts) < min(eval_ts)

    meta = {
        "n_unique_ts": n_ts,
        "n_train_ts": n_train,
        "n_calib_ts": n_calib,
        "n_eval_ts": n_ts - n_train - n_calib,
        "train_ts_range": [min(train_ts), max(train_ts)],
        "calib_ts_range": [min(calib_ts), max(calib_ts)],
        "eval_ts_range": [min(eval_ts), max(eval_ts)],
        "sizes": {
            "train": len(train),
            "calib": len(calib),
            "eval": len(eval_),
        },
        "ordering_rule": "按 ts 升序, 边界落在唯一时间戳之间, 同时间戳整体进入同一段",
    }
    return SplitResult(train, calib, eval_, meta)


def apply_existing_split(
    events: list[dict], meta: dict
) -> tuple[list[dict], list[dict], list[dict], list[dict]]:
    """复用已持久化的切分边界, 返回 (train, calib, eval, held_out)。

    时间戳落在评估段最大时间之后的新事件进入 held_out, 不污染既有划分。
    """

    tr_lo, tr_hi = meta["train_ts_range"]
    ca_lo, ca_hi = meta["calib_ts_range"]
    ev_lo, ev_hi = meta["eval_ts_range"]
    train, calib, eval_, held = [], [], [], []
    for e in events:
        ts = e["ts"]
        if tr_lo <= ts <= tr_hi:
            train.append(e)
        elif ca_lo <= ts <= ca_hi:
            calib.append(e)
        elif ev_lo <= ts <= ev_hi:
            eval_.append(e)
        else:
            held.append(e)
    train.sort(key=lambda e: (e["ts"], e["request_id"]))
    calib.sort(key=lambda e: (e["ts"], e["request_id"]))
    eval_.sort(key=lambda e: (e["ts"], e["request_id"]))
    held.sort(key=lambda e: (e["ts"], e["request_id"]))
    return train, calib, eval_, held
