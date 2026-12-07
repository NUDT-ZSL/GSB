"""Business status codes for the buoy multi-sensor correlation operator.

The task convention requires every business code to be written both as a
stable integer and as an ``E_``-prefixed symbol.  ``Code`` is the single
source of truth: the same table is persisted to ``status_codes.json`` and
``business_codes.tsv`` in the output directory, and every stderr event line
contains the pair ``E_SYMBOL(integer)``.
"""
from __future__ import annotations

import enum
import json
import sys
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TextIO


class Code(enum.IntEnum):
    """Stable business codes.  Values are part of the output contract."""

    E_OK = 0

    # 1xxx — configuration and local data entry
    E_CONFIG_LOADED = 1001
    E_CONFIG_INVALID = 1002
    E_DATA_GENERATED = 1003
    E_DATA_SEED_FIXED = 1004
    E_DATA_READ = 1005
    E_DATA_FILE_MISSING = 1006
    E_DATA_SCHEMA_ERROR = 1007

    # 2xxx — sliding window slicing and validation
    E_WINDOW_SLICE_BATCH = 2000
    E_WINDOW_FULL = 2001
    E_WINDOW_TAIL_TRUNCATED = 2002
    E_WINDOW_TAIL_TOO_SHORT = 2003
    E_WINDOW_MISSING_IMPUTED = 2004
    E_WINDOW_MISSING_EXCEEDED = 2005
    E_MATRIX_ASYMMETRIC = 2006
    E_WINDOW_ZERO_VARIANCE = 2007
    E_WINDOW_REJECTED = 2008

    # 3xxx — blocked Cholesky decomposition
    E_CHOLESKY_BLOCK_OK = 3000
    E_CHOLESKY_NONPOSITIVE_PIVOT = 3001
    E_CHOLESKY_NEGATIVE_RESIDUAL = 3002
    E_DECOMPOSITION_FAILED = 3003

    # 4xxx — blocked symmetric inverse and residual verification
    E_BLOCK_INVERSE_OK = 4000
    E_INVERSE_RESIDUAL_WITHIN_TOL = 4001
    E_INVERSE_RESIDUAL_EXCEEDED = 4002
    E_REGULARIZED_INVERSE = 4003

    # 5xxx — illness assessment and path selection
    E_PATH_NORMAL = 5000
    E_ILL_CONDITIONED = 5001
    E_PATH_DEGRADED_REGULARIZED = 5002

    # 6xxx — independent serial reference comparison
    E_REFERENCE_COMPARED = 6000
    E_REFERENCE_ELEMENT_WITHIN_TOL = 6001
    E_REFERENCE_ELEMENT_EXCEEDED = 6002

    # 7xxx — reproducibility
    E_REPRODUCIBILITY_OK = 7000
    E_REPRODUCIBILITY_MISMATCH = 7001

    # 8xxx — regularization sensitivity analysis
    E_SENSITIVITY_DONE = 8000

    # 9xxx — run lifecycle
    E_RUN_COMPLETE = 9000
    E_RUN_FAILED = 9001


CODE_DESCRIPTIONS: dict[Code, str] = {
    Code.E_OK: "批次处理成功，全部链路校验通过",
    Code.E_CONFIG_LOADED: "已加载流水线配置",
    Code.E_CONFIG_INVALID: "配置字段非法或阈值不自洽",
    Code.E_DATA_GENERATED: "固定种子数据入口已生成读数文件",
    Code.E_DATA_SEED_FIXED: "数据由固定随机种子生成，可复现",
    Code.E_DATA_READ: "已读取浮标传感器逐分钟读数",
    Code.E_DATA_FILE_MISSING: "读数数据文件不存在",
    Code.E_DATA_SCHEMA_ERROR: "读数文件缺少必需列或结构不一致",
    Code.E_WINDOW_SLICE_BATCH: "已按窗口长度与步长切分滑动窗口批次",
    Code.E_WINDOW_FULL: "完整长度窗口，样本数达到窗口长度",
    Code.E_WINDOW_TAIL_TRUNCATED: "尾部窗口被截断，实际样本少于窗口长度",
    Code.E_WINDOW_TAIL_TOO_SHORT: "尾部窗口样本过少，低于最小样本门限，拒绝入算",
    Code.E_WINDOW_MISSING_IMPUTED: "窗口含缺失采样且比例在允许范围内，已窗口均值插补",
    Code.E_WINDOW_MISSING_EXCEEDED: "缺失采样比例超过允许上限，窗口登记拒绝",
    Code.E_MATRIX_ASYMMETRIC: "协方差/方阵对称性偏差超过容差",
    Code.E_WINDOW_ZERO_VARIANCE: "某传感器在窗口内零方差，相关系数无法定义",
    Code.E_WINDOW_REJECTED: "窗口未通过校验，已登记处置标记且不进入分解",
    Code.E_CHOLESKY_BLOCK_OK: "分块 Cholesky 对角块分解成功",
    Code.E_CHOLESKY_NONPOSITIVE_PIVOT: "对角块出现非正主元，矩阵近奇异",
    Code.E_CHOLESKY_NEGATIVE_RESIDUAL: "块更新后残留负定，Cholesky 失败",
    Code.E_DECOMPOSITION_FAILED: "窗口分解失败，已隔离并转入降级路径",
    Code.E_BLOCK_INVERSE_OK: "分块对称求逆完成",
    Code.E_INVERSE_RESIDUAL_WITHIN_TOL: "求逆残差在容差内",
    Code.E_INVERSE_RESIDUAL_EXCEEDED: "求逆残差超过容差",
    Code.E_REGULARIZED_INVERSE: "已对正则化矩阵执行对称分块求逆",
    Code.E_PATH_NORMAL: "窗口走常规分块 Cholesky 求逆路径",
    Code.E_ILL_CONDITIONED: "病态程度超过阈值，标记为病态窗口",
    Code.E_PATH_DEGRADED_REGULARIZED: "窗口走带正则化强度的降级求逆路径",
    Code.E_REFERENCE_COMPARED: "已完成独立串行参考逐元素比对",
    Code.E_REFERENCE_ELEMENT_WITHIN_TOL: "相关系数逐元素误差在容差内",
    Code.E_REFERENCE_ELEMENT_EXCEEDED: "存在超差相关系数元素，已登记窗口与位置",
    Code.E_REPRODUCIBILITY_OK: "相同配置重跑产物逐项一致",
    Code.E_REPRODUCIBILITY_MISMATCH: "相同配置重跑结果不一致",
    Code.E_SENSITIVITY_DONE: "正则化强度敏感性分析完成",
    Code.E_RUN_COMPLETE: "整批流水线运行完成",
    Code.E_RUN_FAILED: "流水线发生致命错误，批次未完成",
}


def symbol_of(code: int | Code) -> str:
    """Return the ``E_`` symbol for an integer code (or ``E_UNKNOWN_<n>``)."""
    if isinstance(code, Code):
        return code.name
    try:
        return Code(int(code)).name
    except ValueError:
        return f"E_UNKNOWN_{int(code)}"


def integer_of(code: int | Code) -> int:
    return int(code)


def level_for(code: int | Code) -> str:
    value = int(code)
    if value in (Code.E_RUN_FAILED, Code.E_CONFIG_INVALID, Code.E_DATA_FILE_MISSING,
                 Code.E_DATA_SCHEMA_ERROR, Code.E_DECOMPOSITION_FAILED,
                 Code.E_CHOLESKY_NONPOSITIVE_PIVOT, Code.E_CHOLESKY_NEGATIVE_RESIDUAL,
                 Code.E_INVERSE_RESIDUAL_EXCEEDED, Code.E_REFERENCE_ELEMENT_EXCEEDED,
                 Code.E_REPRODUCIBILITY_MISMATCH, Code.E_MATRIX_ASYMMETRIC,
                 Code.E_WINDOW_MISSING_EXCEEDED, Code.E_WINDOW_TAIL_TOO_SHORT,
                 Code.E_WINDOW_ZERO_VARIANCE, Code.E_WINDOW_REJECTED):
        return "ERROR"
    if value in (Code.E_WINDOW_TAIL_TRUNCATED, Code.E_WINDOW_MISSING_IMPUTED,
                 Code.E_ILL_CONDITIONED, Code.E_PATH_DEGRADED_REGULARIZED,
                 Code.E_REGULARIZED_INVERSE):
        return "WARN"
    return "INFO"


@dataclass
class Event:
    seq: int
    code: int
    symbol: str
    level: str
    message: str
    buoy_id: str | None = None
    window_id: str | None = None
    fields: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "seq": self.seq,
            "code": self.code,
            "symbol": self.symbol,
            "level": self.level,
            "message": self.message,
            "buoy_id": self.buoy_id,
            "window_id": self.window_id,
            "fields": self.fields,
        }


class Reporter:
    """Collects business events and mirrors ``E_SYMBOL(int)`` lines to stderr."""

    def __init__(self, stream: TextIO | None = None, echo: bool = True) -> None:
        self.stream: TextIO = stream if stream is not None else sys.stderr
        self.echo = echo
        self.events: list[Event] = []
        self.counts: dict[str, int] = {}
        self._seq = 0
        self._lock = threading.Lock()
        try:
            self.stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except Exception:
            pass

    def emit(
        self,
        code: int | Code,
        message: str,
        *,
        level: str | None = None,
        buoy_id: str | None = None,
        window_id: str | None = None,
        **fields: Any,
    ) -> Event:
        with self._lock:
            value = int(code)
            symbol = symbol_of(value)
            chosen_level = level or level_for(value)
            self._seq += 1
            event = Event(
                seq=self._seq,
                code=value,
                symbol=symbol,
                level=chosen_level,
                message=message,
                buoy_id=buoy_id,
                window_id=window_id,
                fields={k: _native(v) for k, v in fields.items()},
            )
            self.events.append(event)
            self.counts[symbol] = self.counts.get(symbol, 0) + 1
            if self.echo:
                parts = [f"[buoy_corr] {symbol}({value})"]
                if buoy_id is not None:
                    parts.append(f"buoy={buoy_id}")
                if window_id is not None:
                    parts.append(f"window={window_id}")
                parts.append(message)
                print(" ".join(parts), file=self.stream, flush=True)
            return event

    def info(self, code: int | Code, message: str, **kwargs: Any) -> Event:
        return self.emit(code, message, level="INFO", **kwargs)

    def warn(self, code: int | Code, message: str, **kwargs: Any) -> Event:
        return self.emit(code, message, level="WARN", **kwargs)

    def error(self, code: int | Code, message: str, **kwargs: Any) -> Event:
        return self.emit(code, message, level="ERROR", **kwargs)

    def write_code_table(self, out_dir: Path) -> None:
        out_dir.mkdir(parents=True, exist_ok=True)
        table = {member.name: int(member) for member in Code}
        (out_dir / "status_codes.json").write_text(
            json.dumps(table, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        lines = ["code\tsymbol\tdescription"]
        for member in Code:
            lines.append(f"{int(member)}\t{member.name}\t{CODE_DESCRIPTIONS[member]}")
        (out_dir / "business_codes.tsv").write_text(
            "\n".join(lines) + "\n", encoding="utf-8"
        )

    def write_events_jsonl(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8") as handle:
            for event in self.events:
                handle.write(json.dumps(event.to_dict(), ensure_ascii=False, sort_keys=True) + "\n")

    def status_payload(self, run_code: Code = Code.E_OK) -> dict[str, Any]:
        return {
            "run_code": int(run_code),
            "run_symbol": run_code.name if isinstance(run_code, Code) else symbol_of(run_code),
            "event_counts": dict(sorted(self.counts.items())),
            "events": [event.to_dict() for event in self.events],
            "code_table": {member.name: int(member) for member in Code},
        }


def _native(value: Any) -> Any:
    """Convert NumPy scalar/array values to JSON-native Python objects."""
    try:
        import numpy as np
    except ImportError:  # pragma: no cover
        return value
    if isinstance(value, np.generic):
        return value.item()
    if isinstance(value, np.ndarray):
        return value.tolist()
    if isinstance(value, dict):
        return {k: _native(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_native(v) for v in value]
    return value
