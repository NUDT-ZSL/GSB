from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from enum import Enum
from typing import Dict, Optional, Tuple


class MechState(str, Enum):
    """机关状态：未触发 / 已触发 / 保持 / 已复位。"""

    UNTRIGGERED = "untriggered"
    TRIGGERED = "triggered"
    HELD = "held"
    RESET = "reset"


ACTIVE_STATES = frozenset({MechState.TRIGGERED, MechState.HELD})

OP_TRIGGER = "trigger"
OP_RESET = "reset"
OP_HOLD = "hold"
VALID_OPS = (OP_TRIGGER, OP_RESET, OP_HOLD)

# 条件表达式为嵌套元组：
#   ("and", e1, e2, ...) / ("or", e1, e2, ...) / ("not", e)
#   ("mech", mech_id, state_name)  state_name in {untriggered, triggered, held, reset, active}
#   ("clue", clue_id)              玩家已持有该线索
#   ("const", bool)
Expr = Tuple


@dataclass(frozen=True)
class InputEvent:
    seq: int
    timestamp: Optional[int]  # 毫秒；None 表示缺失
    op: str
    target: int  # 目标机关编号


@dataclass
class BucketedEvent:
    event: InputEvent
    frame: int
    anomaly: Optional[str] = None


@dataclass
class Mechanism:
    mech_id: int
    condition: Expr
    auto_reset: bool = True  # 保持期间条件不再成立时自动复位


@dataclass
class Clue:
    clue_id: int
    requires_mechs: Tuple[int, ...] = ()
    requires_clues: Tuple[int, ...] = ()


def _canon(expr):
    if isinstance(expr, (tuple, list)):
        return [_canon(e) for e in expr]
    return expr


@dataclass
class ConditionTable:
    """机关条件表 + 线索依赖关系，version 标识一次修订。"""

    version: str
    mechanisms: Dict[int, Mechanism]
    clues: Dict[int, Clue]

    def fingerprint(self) -> str:
        payload = {
            "version": self.version,
            "mechanisms": {
                str(mid): {
                    "condition": _canon(m.condition),
                    "auto_reset": m.auto_reset,
                }
                for mid, m in sorted(self.mechanisms.items())
            },
            "clues": {
                str(cid): {
                    "requires_mechs": list(c.requires_mechs),
                    "requires_clues": list(c.requires_clues),
                }
                for cid, c in sorted(self.clues.items())
            },
        }
        blob = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
        return hashlib.sha1(blob).hexdigest()[:12]
