"""Input models and validation for the local game-tree format."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable


class InputError(ValueError):
    """Raised when a game file or search parameter violates the contract."""


@dataclass
class GameNode:
    source_id: str
    move: str
    evaluation: float
    prior: float
    raw_prior: float | None
    source_index: int
    children: list["GameNode"] = field(default_factory=list)

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "source_id": self.source_id,
            "move": self.move,
            "evaluation": round(self.evaluation, 12),
            "prior": round(self.prior, 12),
            "source_index": self.source_index,
            "children": [child.to_public_dict() for child in self.children],
        }


@dataclass
class GameSpec:
    game_id: str
    title: str
    description: str
    root: GameNode
    source_path: str | None = None

    @property
    def candidates(self) -> list[GameNode]:
        return self.root.children

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "game_id": self.game_id,
            "title": self.title,
            "description": self.description,
            "source_path": self.source_path,
            "root": self.root.to_public_dict(),
        }


def _finite_number(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise InputError(f"{label} 必须是数值")
    number = float(value)
    if not math.isfinite(number):
        raise InputError(f"{label} 必须是有限数值")
    return number


def _normalise_priors(children: list[GameNode]) -> None:
    if not children:
        return
    weights: list[float] = []
    for child in children:
        if child.raw_prior is not None:
            weights.append(max(child.raw_prior, 0.0))
        else:
            weights.append(max(child.evaluation, 1e-9))
    total = sum(weights)
    if total <= 0:
        weights = [1.0 for _ in children]
        total = float(len(children))
    for child, weight in zip(children, weights, strict=True):
        child.prior = weight / total


def _parse_node(
    raw: Any,
    *,
    path: tuple[int, ...],
    seen_ids: set[str],
    depth: int,
) -> GameNode:
    if not isinstance(raw, dict):
        raise InputError(f"节点 {path} 必须是 JSON 对象")
    if depth > 24:
        raise InputError(f"节点 {path} 超过最大深度 24")

    source_id = str(raw.get("id") or _generated_source_id(path))
    if source_id in seen_ids:
        raise InputError(f"节点 id 重复：{source_id}")
    seen_ids.add(source_id)

    move_value = raw.get("move", "")
    if not isinstance(move_value, str):
        raise InputError(f"节点 {source_id} 的 move 必须是字符串")
    move = move_value.strip()
    if depth > 0 and not move:
        raise InputError(f"非根节点 {source_id} 必须提供 move")

    evaluation = _finite_number(raw.get("evaluation", 0.5), f"节点 {source_id} 的 evaluation")
    if not 0.0 <= evaluation <= 1.0:
        raise InputError(f"节点 {source_id} 的 evaluation 必须位于 [0, 1]")

    raw_prior: float | None = None
    if raw.get("prior") is not None:
        raw_prior = _finite_number(raw["prior"], f"节点 {source_id} 的 prior")
        if raw_prior < 0.0:
            raise InputError(f"节点 {source_id} 的 prior 不能为负数")

    raw_children = raw.get("children", [])
    if not isinstance(raw_children, list):
        raise InputError(f"节点 {source_id} 的 children 必须是数组")
    children = [
        _parse_node(
            child,
            path=path + (index,),
            seen_ids=seen_ids,
            depth=depth + 1,
        )
        for index, child in enumerate(raw_children)
    ]
    node = GameNode(
        source_id=source_id,
        move=move,
        evaluation=evaluation,
        prior=1.0 if depth == 0 else 0.0,
        raw_prior=raw_prior,
        source_index=path[-1] if path else 0,
        children=children,
    )
    _normalise_priors(children)
    return node


def _generated_source_id(path: Iterable[int]) -> str:
    parts = list(path)
    return "source-root" if not parts else "source-" + "-".join(str(part) for part in parts)


def parse_game(raw: Any, *, source_path: str | None = None) -> GameSpec:
    """Parse and validate a game-tree payload."""

    if not isinstance(raw, dict):
        raise InputError("棋局文件顶层必须是 JSON 对象")
    root_raw = raw.get("root")
    if not isinstance(root_raw, dict):
        raise InputError("棋局文件必须包含 root 对象")
    root_children = root_raw.get("children")
    if not isinstance(root_children, list) or not root_children:
        raise InputError("root.children 至少需要一个候选着法")
    for index, child in enumerate(root_children):
        if not isinstance(child, dict) or child.get("prior") is None:
            raise InputError(f"根候选着法 #{index + 1} 必须显式提供 prior")

    game_id = raw.get("game_id", "local-game")
    title = raw.get("title", str(game_id))
    description = raw.get("description", "")
    if not isinstance(game_id, str) or not game_id.strip():
        raise InputError("game_id 必须是非空字符串")
    if not isinstance(title, str):
        raise InputError("title 必须是字符串")
    if not isinstance(description, str):
        raise InputError("description 必须是字符串")

    root = _parse_node(root_raw, path=(), seen_ids=set(), depth=0)
    return GameSpec(
        game_id=game_id.strip(),
        title=title.strip() or game_id.strip(),
        description=description.strip(),
        root=root,
        source_path=source_path,
    )


def load_game(path: str | Path) -> GameSpec:
    file_path = Path(path)
    try:
        raw = json.loads(file_path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise InputError(f"找不到棋局文件：{file_path}") from exc
    except json.JSONDecodeError as exc:
        raise InputError(f"棋局 JSON 解析失败：{exc}") from exc
    return parse_game(raw, source_path=str(file_path))
