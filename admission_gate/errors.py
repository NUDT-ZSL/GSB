from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .util import relative_path


@dataclass(frozen=True)
class ContractError:
    code: str
    message: str
    file: str
    pointer: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "file": self.file,
            "message": self.message,
            "pointer": self.pointer,
        }


class ErrorCollector:
    def __init__(self, root: Path):
        self.root = root
        self._errors: list[ContractError] = []
        self._seen: set[tuple[str, str, str, str]] = set()

    def add(self, code: str, message: str, file: str | Path, pointer: str = "") -> None:
        if isinstance(file, Path):
            display = relative_path(file, self.root)
        else:
            display = file
        key = (code, display, pointer, message)
        if key in self._seen:
            return
        self._seen.add(key)
        self._errors.append(ContractError(code, message, display, pointer))

    @property
    def errors(self) -> list[ContractError]:
        return sorted(
            self._errors,
            key=lambda item: (item.file, item.pointer, item.code, item.message),
        )

    def __bool__(self) -> bool:
        return bool(self._errors)

    def to_list(self) -> list[dict[str, Any]]:
        return [error.to_dict() for error in self.errors]


class PolicyError(ValueError):
    def __init__(self, message: str, pointer: str = ""):
        super().__init__(message)
        self.pointer = pointer

