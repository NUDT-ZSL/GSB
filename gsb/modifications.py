"""Apply local rule-card and move modifications deterministically."""

from __future__ import annotations

import copy
from typing import Any

from .errors import ModificationError


def _deep_merge(target: dict, changes: dict) -> None:
    for key, value in changes.items():
        if isinstance(value, dict) and isinstance(target.get(key), dict):
            _deep_merge(target[key], value)
        else:
            target[key] = copy.deepcopy(value)


def _find_move(project: dict, turn: int, index: int, location: str) -> dict:
    for move in project.get("moves", []):
        if move.get("turn") == turn and move.get("index", 0) == index:
            return move
    raise ModificationError(location, f"no move exists for turn {turn}, index {index}")


def _set_json_pointer(root: Any, pointer: str, value: Any, location: str) -> None:
    if not pointer.startswith("/"):
        raise ModificationError(location, "JSON pointer path must start with '/'")
    tokens = [token.replace("~1", "/").replace("~0", "~") for token in pointer[1:].split("/")]
    target = root
    for token in tokens[:-1]:
        if isinstance(target, list):
            try:
                target = target[int(token)]
            except (ValueError, IndexError):
                raise ModificationError(location, f"invalid JSON pointer segment {token!r}") from None
        elif isinstance(target, dict):
            if token not in target:
                raise ModificationError(location, f"JSON pointer segment {token!r} does not exist")
            target = target[token]
        else:
            raise ModificationError(location, f"cannot traverse JSON pointer segment {token!r}")
    last = tokens[-1]
    if isinstance(target, list):
        try:
            target[int(last)] = copy.deepcopy(value)
        except (ValueError, IndexError):
            raise ModificationError(location, f"invalid JSON pointer segment {last!r}") from None
    elif isinstance(target, dict):
        target[last] = copy.deepcopy(value)
    else:
        raise ModificationError(location, "JSON pointer target is not a container")


def apply_modifications(project: dict, modifications: list[dict] | None) -> dict:
    result = copy.deepcopy(project)
    if not modifications:
        return result
    if not isinstance(modifications, list):
        raise ModificationError("/modifications", "modifications must be an array")

    rules = {rule.get("id"): rule for rule in result.get("rules", []) if isinstance(rule, dict)}
    for i, mod in enumerate(modifications):
        loc = f"/modifications/{i}"
        if not isinstance(mod, dict):
            raise ModificationError(loc, "modification must be an object")
        kind = mod.get("type")
        if kind == "rule":
            card_id = mod.get("id")
            if card_id not in rules:
                raise ModificationError(loc, f"unknown rule id {card_id!r}")
            changes = mod.get("changes")
            if not isinstance(changes, dict):
                raise ModificationError(f"{loc}/changes", "changes must be an object")
            _deep_merge(rules[card_id], changes)
        elif kind == "move":
            turn = mod.get("turn")
            index = mod.get("index", 0)
            if not isinstance(turn, int) or isinstance(turn, bool) or not isinstance(index, int):
                raise ModificationError(loc, "move modification needs integer turn and index")
            changes = mod.get("changes")
            if not isinstance(changes, dict):
                raise ModificationError(f"{loc}/changes", "changes must be an object")
            _deep_merge(_find_move(result, turn, index, loc), changes)
        elif kind == "replace":
            pointer = mod.get("path")
            if not isinstance(pointer, str) or "value" not in mod:
                raise ModificationError(loc, "replace modification needs path and value")
            _set_json_pointer(result, pointer, mod["value"], loc)
        elif kind == "delete_rule":
            card_id = mod.get("id")
            if card_id not in rules:
                raise ModificationError(loc, f"unknown rule id {card_id!r}")
            result["rules"] = [r for r in result["rules"] if r.get("id") != card_id]
            rules.pop(card_id, None)
        elif kind == "delete_move":
            turn = mod.get("turn")
            index = mod.get("index", 0)
            move = _find_move(result, turn, index, loc)
            result["moves"].remove(move)
        else:
            raise ModificationError(f"{loc}/type", f"unknown modification type {kind!r}")
    return result
