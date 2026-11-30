from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path
from typing import Any

import yaml

from .errors import ErrorCollector
from .util import get_pointer, pointer_join


def load_structured_file(path: Path, errors: ErrorCollector | None = None) -> Any:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        if errors:
            errors.add("FILE_READ_ERROR", str(exc), path)
        raise
    try:
        if path.suffix.lower() == ".json":
            return _json_compatible(json.loads(text))
        return _json_compatible(yaml.safe_load(text))
    except (json.JSONDecodeError, yaml.YAMLError) as exc:
        pointer = ""
        if hasattr(exc, "problem_mark") and exc.problem_mark is not None:
            pointer = f"line:{exc.problem_mark.line + 1},column:{exc.problem_mark.column + 1}"
        if errors:
            errors.add(
                "DOCUMENT_PARSE_ERROR",
                f"cannot parse {path.name}: {exc}",
                path,
                pointer,
            )
        raise


def _json_compatible(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            str(key): _json_compatible(item)
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple, set)):
        return [_json_compatible(item) for item in value]
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return value


class RefResolver:
    def __init__(self, errors: ErrorCollector):
        self.errors = errors
        self._documents: dict[Path, Any] = {}

    def document_for(self, path: Path) -> Any:
        resolved = path.resolve()
        if resolved not in self._documents:
            self._documents[resolved] = load_structured_file(resolved, self.errors)
        return self._documents[resolved]

    @property
    def loaded_files(self) -> list[Path]:
        return sorted(self._documents, key=lambda path: path.as_posix())

    def resolve_ref(
        self,
        ref: str,
        base_file: Path,
        ref_pointer: str,
    ) -> tuple[Path, Any, str] | None:
        if not isinstance(ref, str) or not ref:
            self.errors.add(
                "UNRESOLVED_REFERENCE",
                "reference must be a non-empty string",
                base_file,
                ref_pointer,
            )
            return None
        file_part, marker, pointer_part = ref.partition("#")
        target_file = base_file
        if file_part:
            target_file = (base_file.parent / file_part).resolve()
            if not target_file.exists():
                self.errors.add(
                    "UNRESOLVED_REFERENCE",
                    f"referenced file does not exist: {file_part}",
                    base_file,
                    ref_pointer,
                )
                return None
        pointer = "/" + pointer_part.lstrip("/") if pointer_part else ""
        try:
            document = self.document_for(target_file)
            target = get_pointer(document, pointer)
        except Exception:
            self.errors.add(
                "UNRESOLVED_REFERENCE",
                f"cannot resolve reference: {ref}",
                base_file,
                ref_pointer,
            )
            return None
        return target_file, target, pointer

    def resolve_schema(
        self,
        node: Any,
        file: Path,
        pointer: str,
        stack: tuple[tuple[str, str], ...] = (),
    ) -> tuple[Path, Any, str, tuple[tuple[str, str], ...]] | None:
        current_node = node
        current_file = file
        current_pointer = pointer
        chain = stack
        while isinstance(current_node, dict) and "$ref" in current_node:
            key = (str(current_file.resolve()), current_pointer)
            if key in chain:
                self.errors.add(
                    "REFERENCE_CYCLE",
                    "cyclic schema reference cannot be normalized",
                    current_file,
                    pointer_join(current_pointer, "$ref"),
                )
                return None
            resolved = self.resolve_ref(
                current_node["$ref"],
                current_file,
                pointer_join(current_pointer, "$ref"),
            )
            if resolved is None:
                return None
            current_file, current_node, current_pointer = resolved
            chain = chain + (key,)
        return current_file, current_node, current_pointer, chain

    def inline_schema(
        self,
        node: Any,
        file: Path,
        pointer: str,
        *,
        stack: tuple[tuple[str, str], ...] = (),
    ) -> Any:
        if isinstance(node, list):
            return [
                self.inline_schema(item, file, pointer_join(pointer, index), stack=stack)
                for index, item in enumerate(node)
            ]
        if not isinstance(node, dict):
            return node
        if "$ref" in node:
            key = (str(file.resolve()), pointer)
            if key in stack:
                return {"type": "object", "x-recursive": True}
            resolved = self.resolve_ref(node["$ref"], file, pointer_join(pointer, "$ref"))
            if resolved is None:
                return {}
            target_file, target_node, target_pointer = resolved
            inlined = self.inline_schema(
                target_node,
                target_file,
                target_pointer,
                stack=stack + (key,),
            )
            siblings = {k: v for k, v in node.items() if k != "$ref"}
            if siblings and isinstance(inlined, dict):
                result = dict(inlined)
                result.update(
                    self.inline_schema(
                        value,
                        file,
                        pointer_join(pointer, key_name),
                        stack=stack,
                    )
                    for key_name, value in siblings.items()
                )
                return result
            return inlined
        return {
            key: self.inline_schema(
                value,
                file,
                pointer_join(pointer, key),
                stack=stack,
            )
            for key, value in node.items()
        }
