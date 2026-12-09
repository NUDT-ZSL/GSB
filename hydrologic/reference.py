"""整块投喂参考解析器（独立实现的递归下降 JSON 扫描器）。

与增量内核 :mod:`hydrologic.kernel` 不共享解析流程，只共享账目结构、
字符串还原原语与裁决口径。它一次性接收完整字节流，输出：

- 每个顶层候选对象的次序、起止字节与 accepted/rejected/truncated 状态；
- 流中每个 JSON 对象（含嵌套）的逐键出现序列、字节区间与值；
- 重复键裁决（由 ledger.adjudicate_* 统一标注）；
- 超深对象的 DEPTH_EXCEEDED 错误（顶层起始字节 + 违规开括号偏移），
  并用字符串感知的括号匹配恢复到下一可信顶层对象。
"""

from __future__ import annotations

from typing import Any

from . import config
from .jsoncodec import decode_json_string, parse_number_token
from .ledger import (
    adjudicate_result,
    MSG_TRUNCATED_EOF,
    MSG_TRUNCATED_KEY,
    depth_exceeded_message,
    make_error,
    make_key_occurrence,
    make_object_record,
    make_top_outcome,
    new_result,
)

WS = frozenset(b" \t\r\n")
OBJECT_OPEN = ord("{")
OBJECT_CLOSE = ord("}")
ARRAY_OPEN = ord("[")
ARRAY_CLOSE = ord("]")
QUOTE = ord('"')
BACKSLASH = ord("\\")
COLON = ord(":")
COMMA = ord(",")


class _DepthLimit(Exception):
    def __init__(self, violation_at: int, depth: int) -> None:
        self.violation_at = violation_at
        self.depth = depth


class _Truncated(Exception):
    def __init__(self, stage: str, **info: Any) -> None:
        self.stage = stage
        self.info = info


class _ParseError(Exception):
    def __init__(self, message: str, offset: int) -> None:
        super().__init__(message)
        self.offset = offset


def skip_ws(data: bytes, i: int) -> int:
    n = len(data)
    while i < n and data[i] in WS:
        i += 1
    return i


def find_string_end(data: bytes, start: int) -> int | None:
    """从字符串内容首字节 start 扫描，返回未转义闭合引号的下标；EOF 返回 None。"""
    n = len(data)
    escaped = False
    i = start
    while i < n:
        byte = data[i]
        if escaped:
            escaped = False
        elif byte == BACKSLASH:
            escaped = True
        elif byte == QUOTE:
            return i
        i += 1
    return None


def scan_matching_brace(data: bytes, start: int) -> int:
    """从 ``start`` 处的 ``{`` 做字符串感知括号匹配，返回匹配 ``}`` 之后的偏移。"""
    n = len(data)
    depth = 0
    in_string = False
    escaped = False
    i = start
    while i < n:
        byte = data[i]
        if in_string:
            if escaped:
                escaped = False
            elif byte == BACKSLASH:
                escaped = True
            elif byte == QUOTE:
                in_string = False
        else:
            if byte == QUOTE:
                in_string = True
            elif byte == OBJECT_OPEN:
                depth += 1
            elif byte == OBJECT_CLOSE:
                depth -= 1
                if depth == 0:
                    return i + 1
        i += 1
    return n


class WholeReferenceParser:
    def __init__(
        self,
        data: bytes,
        max_depth: int = config.MAX_NESTING_DEPTH,
        strategy: str = config.DUPLICATE_KEY_STRATEGY,
    ) -> None:
        self.data = data
        self.n = len(data)
        self.i = 0
        self.max_depth = max_depth
        self.strategy = strategy
        self.result = new_result()
        self.object_id = 0
        self.top_seq = 0

    # -- 入口 --------------------------------------------------------------

    def parse(self) -> dict[str, Any]:
        while True:
            self.i = skip_ws(self.data, self.i)
            if self.i >= self.n:
                break
            byte = self.data[self.i]
            if byte == OBJECT_OPEN:
                self._parse_top_object()
            elif byte == ARRAY_OPEN:
                self._parse_top_array()
            else:
                offset = self.i
                self.result["errors"].append(
                    make_error(
                        category="UNEXPECTED_ROOT_BYTE",
                        start=offset,
                        end=offset + 1,
                        message=f"root level expected object/array but got byte 0x{byte:02x}",
                    )
                )
                next_brace = self.data.find(b"{", offset + 1)
                if next_brace < 0:
                    break
                self.i = next_brace
        adjudicate_result(self.result, self.strategy)
        return self.result

    # -- 顶层对象（含深度拒绝恢复与截断账目） -------------------------------

    def _parse_top_object(self) -> None:
        start = self.i
        self.top_seq += 1
        seq = self.top_seq
        top_id = self.object_id
        self.object_id += 1
        record = make_object_record(top_id, top_id, "$", 1, start)
        snapshot_objects = len(self.result["objects"])
        snapshot_tops = len(self.result["top"])
        self.result["objects"].append(record)
        try:
            self._parse_object_body(record, depth=1, path="$")
            record["end"] = self.i
            self.result["top"].append(
                make_top_outcome(
                    seq=seq, object_id=top_id, start=start, end=self.i, status="accepted"
                )
            )
        except _DepthLimit as exc:
            del self.result["objects"][snapshot_objects:]
            del self.result["top"][snapshot_tops:]
            end = scan_matching_brace(self.data, start)
            self.result["errors"].append(
                make_error(
                    category=config.DEPTH_ERROR_CATEGORY,
                    start=start,
                    end=end,
                    top_start=start,
                    violation_at=exc.violation_at,
                    depth=exc.depth,
                    limit=self.max_depth,
                    seq=seq,
                    message=depth_exceeded_message(start, exc.violation_at, exc.depth, self.max_depth),
                )
            )
            self.result["top"].append(
                make_top_outcome(
                    seq=seq,
                    object_id=None,
                    start=start,
                    end=end,
                    status="rejected",
                    category=config.DEPTH_ERROR_CATEGORY,
                )
            )
            self.i = end
        except _Truncated as exc:
            record["end"] = self.n
            category = config.TRUNCATED_KEY_CATEGORY if exc.stage == "key" else config.TRUNCATED_EOF_CATEGORY
            partial = exc.info.get("partial_key")
            error_start = partial["token_start"] if partial is not None else start
            message = MSG_TRUNCATED_KEY if exc.stage == "key" else MSG_TRUNCATED_EOF
            self.result["errors"].append(
                make_error(
                    category=category,
                    start=error_start,
                    end=self.n,
                    top_start=start,
                    seq=seq,
                    message=message,
                )
            )
            self.result["top"].append(
                make_top_outcome(
                    seq=seq,
                    object_id=top_id,
                    start=start,
                    end=self.n,
                    status="truncated",
                    category=category,
                )
            )
            self.i = self.n  # 截断即 EOF，避免主循环把残键引号再当根字节

    def _parse_top_array(self) -> None:
        start = self.i
        self.top_seq += 1
        seq = self.top_seq
        snapshot_objects = len(self.result["objects"])
        try:
            self._parse_array_body(depth=1, path="$")
            self.result["top"].append(
                make_top_outcome(seq=seq, object_id=None, start=start, end=self.i, status="accepted")
            )
        except _DepthLimit as exc:
            del self.result["objects"][snapshot_objects:]
            end = scan_matching_brace(self.data, start)
            self.result["errors"].append(
                make_error(
                    category=config.DEPTH_ERROR_CATEGORY,
                    start=start,
                    end=end,
                    top_start=start,
                    violation_at=exc.violation_at,
                    depth=exc.depth,
                    limit=self.max_depth,
                    seq=seq,
                    message=depth_exceeded_message(start, exc.violation_at, exc.depth, self.max_depth),
                )
            )
            self.result["top"].append(
                make_top_outcome(
                    seq=seq, object_id=None, start=start, end=end,
                    status="rejected", category=config.DEPTH_ERROR_CATEGORY,
                )
            )
            self.i = end
        except _Truncated:
            self.result["errors"].append(
                make_error(
                    category=config.TRUNCATED_EOF_CATEGORY, start=start, end=self.n,
                    top_start=start, seq=seq, message="top-level array truncated at EOF",
                )
            )
            self.result["top"].append(
                make_top_outcome(
                    seq=seq, object_id=None, start=start, end=self.n,
                    status="truncated", category=config.TRUNCATED_EOF_CATEGORY,
                )
            )
            self.i = self.n

    # -- 对象体 -------------------------------------------------------------

    def _parse_object_body(self, record: dict[str, Any], depth: int, path: str) -> None:
        # self.i 指向 '{'
        self.i += 1
        while True:
            self.i = skip_ws(self.data, self.i)
            if self.i >= self.n:
                raise _Truncated("structure")
            byte = self.data[self.i]
            if byte == OBJECT_CLOSE:
                self.i += 1
                record["end"] = self.i
                return
            if byte != QUOTE:
                raise _ParseError(f"expected key string but got byte 0x{byte:02x}", self.i)
            key = self._read_key(record)
            self.i = skip_ws(self.data, self.i)
            if self.i >= self.n or self.data[self.i] != COLON:
                raise _Truncated("after_key", key_name=key["name"])
            self.i += 1
            self.i = skip_ws(self.data, self.i)
            if self.i >= self.n:
                record["keys"].append(key)
                raise _Truncated("after_colon", partial_key=key)
            descriptor = self._parse_value(depth + 1, f'{path}[{json_quote(key["name"])}]')
            key.update(descriptor)
            record["keys"].append(key)
            self.i = skip_ws(self.data, self.i)
            if self.i >= self.n:
                raise _Truncated("after_value")
            byte = self.data[self.i]
            if byte == COMMA:
                self.i += 1
                continue
            if byte == OBJECT_CLOSE:
                self.i += 1
                record["end"] = self.i
                return
            raise _ParseError(f"expected ',' or '}}' but got byte 0x{byte:02x}", self.i)

    def _read_key(self, record: dict[str, Any]) -> dict[str, Any]:
        token_start = self.i
        content_start = self.i + 1
        close = find_string_end(self.data, content_start)
        if close is None:
            raw = self.data[content_start:self.n]
            name = decode_json_string(raw)
            partial = make_key_occurrence(
                occ=len(record["keys"]) + 1,
                name=name,
                token_start=token_start,
                token_end=None,
                content_start=content_start,
                content_end=self.n,
                complete=False,
            )
            record["keys"].append(partial)
            raise _Truncated("key", partial_key=partial)
        token_end = close + 1
        name = decode_json_string(self.data[content_start:close])
        key = make_key_occurrence(
            occ=len(record["keys"]) + 1,
            name=name,
            token_start=token_start,
            token_end=token_end,
            content_start=content_start,
            content_end=close,
        )
        self.i = token_end
        return key

    # -- 数组体 -------------------------------------------------------------

    def _parse_array_body(self, depth: int, path: str) -> None:
        self.i += 1  # consume '['
        index = 0
        while True:
            self.i = skip_ws(self.data, self.i)
            if self.i >= self.n:
                raise _Truncated("array")
            byte = self.data[self.i]
            if byte == ARRAY_CLOSE:
                self.i += 1
                return
            self._parse_value(depth + 1, f"{path}[{index}]")
            index += 1
            self.i = skip_ws(self.data, self.i)
            if self.i >= self.n:
                raise _Truncated("array")
            byte = self.data[self.i]
            if byte == COMMA:
                self.i += 1
                continue
            if byte == ARRAY_CLOSE:
                self.i += 1
                return
            raise _ParseError(f"expected ',' or ']' but got byte 0x{byte:02x}", self.i)

    # -- 值 ----------------------------------------------------------------

    def _parse_value(self, depth: int, path: str) -> dict[str, Any]:
        if self.i >= self.n:
            raise _Truncated("value")
        byte = self.data[self.i]
        if byte == QUOTE:
            start = self.i
            content_start = self.i + 1
            close = find_string_end(self.data, content_start)
            if close is None:
                raise _Truncated("string_value", token_start=start)
            value = decode_json_string(self.data[content_start:close])
            self.i = close + 1
            return {
                "value_kind": "string",
                "value": value,
                "number_text": None,
                "value_start": start,
                "value_end": close + 1,
                "value_ref": None,
            }
        if byte == OBJECT_OPEN:
            if depth > self.max_depth:
                raise _DepthLimit(self.i, depth)
            child_id = self.object_id
            self.object_id += 1
            child = make_object_record(child_id, self._current_top_id(), path, depth, self.i)
            self.result["objects"].append(child)
            self._parse_object_body(child, depth, path)
            return {
                "value_kind": "object",
                "value": None,
                "number_text": None,
                "value_start": child["start"],
                "value_end": child["end"],
                "value_ref": child_id,
            }
        if byte == ARRAY_OPEN:
            if depth > self.max_depth:
                raise _DepthLimit(self.i, depth)
            start = self.i
            self._parse_array_body(depth, path)
            return {
                "value_kind": "array",
                "value": None,
                "number_text": None,
                "value_start": start,
                "value_end": self.i,
                "value_ref": None,
            }
        if self._is_bare_start(byte):
            return self._parse_bare()
        raise _ParseError(f"unexpected value byte 0x{byte:02x}", self.i)

    def _current_top_id(self) -> int:
        # 嵌套对象的 top_id 继承当前顶层对象 id：最近一个 depth==1 的对象记录
        for record in reversed(self.result["objects"]):
            if record["depth"] == 1:
                return record["object_id"]
        return self.object_id - 1

    @staticmethod
    def _is_bare_start(byte: int) -> bool:
        return (
            48 <= byte <= 57
            or byte in (ord("-"), ord("t"), ord("f"), ord("n"))
        )

    def _parse_bare(self) -> dict[str, Any]:
        start = self.i
        n = self.n
        while self.i < n and self.data[self.i] not in b" \t\r\n,}]":
            self.i += 1
        text = self.data[start:self.i].decode("ascii", errors="replace")
        if text == "true":
            return {"value_kind": "boolean", "value": True, "number_text": None,
                    "value_start": start, "value_end": self.i, "value_ref": None}
        if text == "false":
            return {"value_kind": "boolean", "value": False, "number_text": None,
                    "value_start": start, "value_end": self.i, "value_ref": None}
        if text == "null":
            return {"value_kind": "null", "value": None, "number_text": None,
                    "value_start": start, "value_end": self.i, "value_ref": None}
        try:
            number = parse_number_token(text)
        except ValueError as exc:
            raise _Truncated("bare_token", token_start=start, text=text) from exc
        kind = "number"
        return {"value_kind": kind, "value": number, "number_text": text,
                "value_start": start, "value_end": self.i, "value_ref": None}


def json_quote(name: str) -> str:
    """生成路径片段中使用的 JSON 引号键（仅用于可读 path，不参与比对键序）。"""
    from .jsoncodec import quote_string

    return quote_string(name, ascii_escape=False).decode("utf-8")


def parse_whole(
    data: bytes,
    max_depth: int = config.MAX_NESTING_DEPTH,
    strategy: str = config.DUPLICATE_KEY_STRATEGY,
) -> dict[str, Any]:
    return WholeReferenceParser(data, max_depth=max_depth, strategy=strategy).parse()
