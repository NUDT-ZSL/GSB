"""语义版本与版本范围解析（仅依赖标准库）。

版本字符串采用 ``主版本.次版本.修订号`` 三段数字形式（``X.Y.Z``），
不接受预发布后缀，以保证固定种子重跑时结果逐字段一致。

版本范围由若干空格分隔的约束子句组成，全部满足才视为落入范围：

* ``>=1.2.0``、``>1.2.0``、``<=1.2.0``、``<1.2.0``、``==1.2.0``、``!=1.2.0``；
* 单独的 ``1.2.0`` 等价于 ``==1.2.0``；
* ``*`` 表示不做任何限制。
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import total_ordering
from typing import List, Sequence, Tuple


class VersionError(ValueError):
    """版本或版本范围声明不可解析时抛出。"""


@total_ordering
@dataclass(frozen=True)
class Version:
    """不可变语义版本，按数字元组比较。"""

    major: int
    minor: int
    patch: int

    @classmethod
    def parse(cls, text: object) -> "Version":
        if not isinstance(text, str) or not text:
            raise VersionError(f"版本声明必须是非空字符串，实际为 {text!r}")
        parts = text.strip().split(".")
        if len(parts) != 3:
            raise VersionError(f"版本 {text!r} 必须形如 X.Y.Z")
        numbers: List[int] = []
        for part in parts:
            if not part.isdigit():
                raise VersionError(f"版本 {text!r} 含非数字段 {part!r}")
            numbers.append(int(part))
        return cls(numbers[0], numbers[1], numbers[2])

    @property
    def tuple(self) -> Tuple[int, int, int]:
        return (self.major, self.minor, self.patch)

    def __str__(self) -> str:
        return f"{self.major}.{self.minor}.{self.patch}"

    def __lt__(self, other: object) -> bool:
        if not isinstance(other, Version):
            return NotImplemented
        return self.tuple < other.tuple

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Version):
            return NotImplemented
        return self.tuple == other.tuple

    def __hash__(self) -> int:
        return hash(self.tuple)


_OPS = (">=", "<=", "==", "!=", ">", "<")


@dataclass(frozen=True)
class Constraint:
    """单条版本约束，例如 ``>=1.2.0``。"""

    op: str
    version: Version

    def satisfies(self, candidate: Version) -> bool:
        if self.op == ">=":
            return candidate >= self.version
        if self.op == "<=":
            return candidate <= self.version
        if self.op == ">":
            return candidate > self.version
        if self.op == "<":
            return candidate < self.version
        if self.op == "==":
            return candidate == self.version
        if self.op == "!=":
            return candidate != self.version
        raise VersionError(f"未知比较运算符 {self.op!r}")

    def __str__(self) -> str:
        return f"{self.op}{self.version}"


@dataclass(frozen=True)
class VersionRange:
    """由若干约束合取而成的版本范围声明。"""

    raw: str
    constraints: Tuple[Constraint, ...]

    @classmethod
    def parse(cls, text: object) -> "VersionRange":
        if not isinstance(text, str) or not text.strip():
            raise VersionError(f"版本范围声明必须是非空字符串，实际为 {text!r}")
        raw = text.strip()
        if raw == "*":
            return cls(raw=raw, constraints=())
        constraints: List[Constraint] = []
        for token in raw.split():
            op = next((candidate for candidate in _OPS if token.startswith(candidate)), None)
            if op is None:
                op = "=="
                version_text = token
            else:
                version_text = token[len(op) :]
            constraints.append(Constraint(op=op, version=Version.parse(version_text)))
        return cls(raw=raw, constraints=tuple(constraints))

    def satisfies(self, candidate: Version) -> bool:
        return all(constraint.satisfies(candidate) for constraint in self.constraints)

    @property
    def is_any(self) -> bool:
        return not self.constraints

    def __str__(self) -> str:
        return self.raw


def latest_satisfying(versions: Sequence[Version], version_range: VersionRange) -> Version | None:
    """返回 ``versions`` 中落入 ``version_range`` 的最新版本，没有则返回 ``None``。"""
    eligible = sorted(
        (version for version in versions if version_range.satisfies(version)),
        reverse=True,
    )
    return eligible[0] if eligible else None
