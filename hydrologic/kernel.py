"""增量块投喂解析内核（网关侧实现，热路径精简版）。

与 :mod:`hydrologic.reference` 相互独立：本内核是持久化字节状态机，
``feed(chunk)`` 可按任意小块（逐字节 / 随机小块 / 大块）重复投喂，
词法状态（字符串、转义、裸 token、容器栈、绝对偏移、深度）全部跨块保持。

热循环按“每字节尽量少的 Python 调用”组织：字符串/裸 token 在 ``feed``
内联扫描，结构字节统一进入 :meth:`StreamKernel._dispatch` 单分发。
语义与账目结构和整块参考严格同构。
"""

from __future__ import annotations

from typing import Any

from . import config
from .jsoncodec import decode_json_string, parse_number_token, quote_string
from .ledger import (
    MSG_TRUNCATED_EOF,
    MSG_TRUNCATED_KEY,
    adjudicate_object_keys,
    depth_exceeded_message,
    make_error,
    make_key_occurrence,
    make_object_record,
    make_top_outcome,
    new_result,
)

WS_BYTES = frozenset(b" \t\r\n")
BARE_DELIMITERS = frozenset(b" \t\r\n,}]:")
OBJECT_OPEN = ord("{")
OBJECT_CLOSE = ord("}")
ARRAY_OPEN = ord("[")
ARRAY_CLOSE = ord("]")
QUOTE = ord('"')
BACKSLASH = ord("\\")
COLON = ord(":")
COMMA = ord(",")
MINUS = ord("-")
LITERAL_START = frozenset((ord("t"), ord("f"), ord("n")))

PHASE_EXPECT_MEMBER = "expect_member"
PHASE_EXPECT_COLON = "expect_colon"
PHASE_EXPECT_VALUE = "expect_value"
PHASE_AFTER_VALUE = "after_value"


class Frame:
    __slots__ = ("kind", "depth", "start", "path", "record", "phase",
                 "pending_key", "elem_count", "key_count", "name_counts")

    def __init__(self, kind, depth, start, path, record, phase):
        self.kind = kind
        self.depth = depth
        self.start = start
        self.path = path
        self.record = record
        self.phase = phase
        self.pending_key = None
        self.elem_count = 0
        self.key_count = 0
        self.name_counts: dict[str, int] = {}


class Sink:
    def on_object(self, record): ...
    def on_top(self, outcome): ...
    def on_error(self, error): ...


class CollectSink(Sink):
    """收集完整 ParseResult（正确性核验与账目落盘使用）。"""

    def __init__(self):
        self.result = new_result()

    def on_object(self, record):
        self.result["objects"].append(record)

    def on_top(self, outcome):
        self.result["top"].append(outcome)

    def on_error(self, error):
        self.result["errors"].append(error)


class CountSink(Sink):
    """性能测试用计数 sink：不保留账目对象，避免内存随报文增长。"""

    def __init__(self):
        self.object_records = 0
        self.key_occurrences = 0
        self.dropped_keys = 0
        self.top_outcomes = 0
        self.top_accepted = 0
        self.top_rejected = 0
        self.top_truncated = 0
        self.errors = 0

    def on_object(self, record):
        self.object_records += 1
        keys = record["keys"]
        self.key_occurrences += len(keys)
        if "_dropped" in record:
            self.dropped_keys += record["_dropped"]
        else:
            self.dropped_keys += sum(1 for key in keys if key["decision"] == "dropped")

    def on_top(self, outcome):
        self.top_outcomes += 1
        if outcome["status"] == "accepted":
            self.top_accepted += 1
        elif outcome["status"] == "rejected":
            self.top_rejected += 1
        elif outcome["status"] == "truncated":
            self.top_truncated += 1

    def on_error(self, error):
        self.errors += 1


class StreamKernel:
    """增量 JSON 观测流内核。"""

    __slots__ = (
        "max_depth", "strategy", "sink", "pos", "frames",
        "in_string", "string_target", "string_start", "escaped",
        "strbuf", "_sappend", "tokbuf", "_tappend", "tok_start",
        "top_seq", "next_object_id", "current_top_seq", "current_top_id",
        "recovering", "rec_stack", "rec_in_string", "rec_escaped", "rec_error",
        "lean",
    )

    def __init__(self, *, max_depth=config.MAX_NESTING_DEPTH,
                 strategy=config.DUPLICATE_KEY_STRATEGY, sink=None, lean=False):
        self.max_depth = max_depth
        self.strategy = strategy
        self.sink = sink or CollectSink()
        # lean=True：词法/状态/深度/同名键计数与完整模式完全相同，
        # 仅跳过逐键账目字典物化，供 100MB 吞吐压力测试使用。
        self.lean = lean

        self.pos = 0
        self.frames: list[Frame] = []

        self.in_string = False
        self.string_target = None
        self.string_start = -1
        self.escaped = False
        self.strbuf = bytearray()
        self._sappend = self.strbuf.append

        self.tokbuf = bytearray()
        self._tappend = self.tokbuf.append
        self.tok_start = -1

        self.top_seq = 0
        self.next_object_id = 0
        self.current_top_seq = None
        self.current_top_id = None

        self.recovering = False
        self.rec_stack: list[int] = []
        self.rec_in_string = False
        self.rec_escaped = False
        self.rec_error = None

    # ---------------------------------------------------------------- feed

    def feed(self, chunk: bytes) -> None:
        for byte in chunk:
            offset = self.pos
            self.pos += 1

            if self.recovering:
                self._recovery_step(byte, offset)
                continue

            if self.in_string:
                if self.escaped:
                    self.escaped = False
                    self._sappend(byte)
                elif byte == BACKSLASH:
                    self.escaped = True
                    self._sappend(byte)
                elif byte == QUOTE:
                    self._finish_string(offset)
                else:
                    self._sappend(byte)
                continue

            if self.tok_start >= 0:
                if byte not in BARE_DELIMITERS:
                    self._tappend(byte)
                else:
                    self._finish_bare(offset)
                    self._dispatch(byte, offset)
                continue

            self._dispatch(byte, offset)

    def finish(self) -> None:
        """流结束：冲刷未闭合词法/结构，产出与参考同构的截断账目。"""
        if self.recovering:
            error = self.rec_error
            if error is not None:
                error["end"] = self.pos
                self.sink.on_error(error)
                self.sink.on_top(make_top_outcome(
                    seq=error["seq"], object_id=None,
                    start=error["top_start"], end=self.pos,
                    status="rejected", category=config.DEPTH_ERROR_CATEGORY,
                ))
            self._reset_recovery()
            return

        if self.in_string and self.string_target == "key" and self.frames:
            frame = self.frames[0]
            if frame.record is not None:
                name = decode_json_string(bytes(self.strbuf))
                partial = make_key_occurrence(
                    occ=len(frame.record["keys"]) + 1,
                    name=name,
                    token_start=self.string_start,
                    token_end=None,
                    content_start=self.string_start + 1,
                    content_end=self.pos,
                    complete=False,
                )
                frame.record["keys"].append(partial)
                frame.record["end"] = self.pos
                adjudicate_object_keys(frame.record, self.strategy)
                self.sink.on_object(frame.record)
                self.sink.on_top(make_top_outcome(
                    seq=self.current_top_seq,
                    object_id=frame.record["object_id"],
                    start=frame.start, end=self.pos,
                    status="truncated", category=config.TRUNCATED_KEY_CATEGORY,
                ))
                self.sink.on_error(make_error(
                    category=config.TRUNCATED_KEY_CATEGORY,
                    start=self.string_start, end=self.pos,
                    top_start=frame.start, seq=self.current_top_seq,
                    message=MSG_TRUNCATED_KEY,
                ))
            self._reset_lexical()
            self.frames = []
            self.current_top_seq = None
            self.current_top_id = None
            return

        if self.tok_start >= 0:
            self._finish_bare(self.pos)

        if self.frames:
            top_frame = self.frames[0]
            if top_frame.record is not None and top_frame.record["end"] is None:
                top_frame.record["end"] = self.pos
                adjudicate_object_keys(top_frame.record, self.strategy)
                self.sink.on_object(top_frame.record)
                self.sink.on_top(make_top_outcome(
                    seq=self.current_top_seq,
                    object_id=top_frame.record["object_id"],
                    start=top_frame.start, end=self.pos,
                    status="truncated", category=config.TRUNCATED_EOF_CATEGORY,
                ))
                self.sink.on_error(make_error(
                    category=config.TRUNCATED_EOF_CATEGORY,
                    start=top_frame.start, end=self.pos,
                    top_start=top_frame.start, seq=self.current_top_seq,
                    message=MSG_TRUNCATED_EOF,
                ))
            self.frames = []
            self.current_top_seq = None
            self.current_top_id = None

    # ------------------------------------------------------------- lexical

    def _reset_lexical(self) -> None:
        self.in_string = False
        self.string_target = None
        self.string_start = -1
        self.escaped = False
        self.strbuf.clear()
        self.tokbuf.clear()
        self.tok_start = -1

    def _start_string(self, target: str, offset: int) -> None:
        self.in_string = True
        self.string_target = target
        self.string_start = offset
        self.escaped = False
        self.strbuf.clear()

    def _finish_string(self, close_offset: int) -> None:
        token_start = self.string_start
        token_end = close_offset + 1
        content_end = close_offset
        target = self.string_target
        if target == "key":
            decoded = decode_json_string(bytes(self.strbuf))
        elif self.lean:
            decoded = None
        else:
            decoded = decode_json_string(bytes(self.strbuf))
        self.strbuf.clear()
        self.in_string = False
        self.string_target = None
        self.escaped = False

        if target == "key":
            frame = self.frames[-1]
            if self.lean:
                frame.key_count += 1
                frame.name_counts[decoded] = frame.name_counts.get(decoded, 0) + 1
                frame.phase = PHASE_EXPECT_COLON
                return
            key = make_key_occurrence(
                occ=len(frame.record["keys"]) + 1,
                name=decoded,
                token_start=token_start,
                token_end=token_end,
                content_start=token_start + 1,
                content_end=content_end,
            )
            frame.record["keys"].append(key)
            frame.pending_key = key
            frame.phase = PHASE_EXPECT_COLON
        else:
            if self.lean:
                self._attach_value({
                    "value_kind": "string", "value": None, "number_text": None,
                    "value_start": token_start, "value_end": token_end, "value_ref": None,
                })
                return
            self._attach_value({
                "value_kind": "string", "value": decoded, "number_text": None,
                "value_start": token_start, "value_end": token_end, "value_ref": None,
            })

    def _start_bare(self, byte: int, offset: int) -> None:
        self.tokbuf.clear()
        self.tok_start = offset
        self._tappend(byte)

    def _finish_bare(self, end_offset: int) -> None:
        start = self.tok_start
        text = bytes(self.tokbuf).decode("ascii", errors="replace")
        self.tokbuf.clear()
        self.tok_start = -1
        if text == "true":
            descriptor = {"value_kind": "boolean", "value": True, "number_text": None,
                          "value_start": start, "value_end": end_offset, "value_ref": None}
        elif text == "false":
            descriptor = {"value_kind": "boolean", "value": False, "number_text": None,
                          "value_start": start, "value_end": end_offset, "value_ref": None}
        elif text == "null":
            descriptor = {"value_kind": "null", "value": None, "number_text": None,
                          "value_start": start, "value_end": end_offset, "value_ref": None}
        else:
            try:
                number = parse_number_token(text)
            except ValueError:
                number = text
            descriptor = {"value_kind": "number", "value": number, "number_text": text,
                          "value_start": start, "value_end": end_offset, "value_ref": None}
        self._attach_value(descriptor)

    # ----------------------------------------------------------- dispatch

    def _dispatch(self, byte: int, offset: int) -> None:
        frames = self.frames
        if not frames:
            self._root_byte(byte, offset)
            return
        frame = frames[-1]
        if byte in WS_BYTES:
            return

        if frame.kind == "obj":
            phase = frame.phase
            if phase == PHASE_EXPECT_MEMBER:
                if byte == QUOTE:
                    self._start_string("key", offset)
                elif byte == OBJECT_CLOSE:
                    self._close_container(offset + 1)
                else:
                    self._unexpected(byte, offset, "object member/key or '}'")
                return
            if phase == PHASE_EXPECT_COLON:
                if byte == COLON:
                    frame.phase = PHASE_EXPECT_VALUE
                else:
                    self._unexpected(byte, offset, "':' after key")
                return
            if phase == PHASE_EXPECT_VALUE:
                self._start_value(frame, byte, offset)
                return
            if byte == COMMA:
                frame.phase = PHASE_EXPECT_MEMBER
            elif byte == OBJECT_CLOSE:
                self._close_container(offset + 1)
            else:
                self._unexpected(byte, offset, "',' or '}' after value")
            return

        # array frame
        if frame.phase == PHASE_EXPECT_VALUE:
            if byte == ARRAY_CLOSE:
                self._close_container(offset + 1)
            else:
                self._start_value(frame, byte, offset)
            return
        if byte == COMMA:
            frame.phase = PHASE_EXPECT_VALUE
        elif byte == ARRAY_CLOSE:
            self._close_container(offset + 1)
        else:
            self._unexpected(byte, offset, "',' or ']' after array element")

    def _root_byte(self, byte: int, offset: int) -> None:
        if byte in WS_BYTES:
            return
        if byte == OBJECT_OPEN:
            self._open_top_object(offset)
        elif byte == ARRAY_OPEN:
            self._open_top_array(offset)
        else:
            self.sink.on_error(make_error(
                category="UNEXPECTED_ROOT_BYTE", start=offset, end=offset + 1,
                seq=self.top_seq + 1,
                message=f"root level expected JSON object/array but got byte 0x{byte:02x}",
            ))

    def _open_top_object(self, offset: int) -> None:
        self.top_seq += 1
        seq = self.top_seq
        if self.lean:
            self.frames.append(Frame("obj", 1, offset, "$", None, PHASE_EXPECT_MEMBER))
            self.current_top_seq = seq
            self.current_top_id = None
            return
        object_id = self.next_object_id
        self.next_object_id += 1
        record = make_object_record(object_id, object_id, "$", 1, offset)
        self.frames.append(Frame("obj", 1, offset, "$", record, PHASE_EXPECT_MEMBER))
        self.current_top_seq = seq
        self.current_top_id = object_id

    def _open_top_array(self, offset: int) -> None:
        self.top_seq += 1
        self.frames.append(Frame("arr", 1, offset, "$", None, PHASE_EXPECT_VALUE))
        self.current_top_seq = self.top_seq
        self.current_top_id = None

    def _start_value(self, frame: Frame, byte: int, offset: int) -> None:
        if byte == QUOTE:
            self._start_string("value", offset)
        elif byte == OBJECT_OPEN:
            self._open_child(frame, "obj", offset, byte)
        elif byte == ARRAY_OPEN:
            self._open_child(frame, "arr", offset, byte)
        elif 48 <= byte <= 57 or byte == MINUS or byte in LITERAL_START:
            self._start_bare(byte, offset)
        else:
            self._unexpected(byte, offset, "JSON value")

    def _child_path(self, parent: Frame) -> str:
        if parent.kind == "obj":
            key = parent.pending_key
            name = key["name"] if key is not None else ""
            return f"{parent.path}[{quote_string(name).decode('utf-8')}]"
        return f"{parent.path}[{parent.elem_count}]"

    def _open_child(self, parent: Frame, kind: str, offset: int, open_byte: int) -> None:
        new_depth = parent.depth + 1
        if new_depth > self.max_depth:
            self._reject_depth(parent, offset, new_depth, open_byte)
            return
        path = self._child_path(parent)
        if kind == "obj":
            if self.lean:
                self.frames.append(Frame("obj", new_depth, offset, path, None, PHASE_EXPECT_MEMBER))
                return
            object_id = self.next_object_id
            self.next_object_id += 1
            top_id = self.current_top_id if self.current_top_id is not None else object_id
            record = make_object_record(object_id, top_id, path, new_depth, offset)
            frame = Frame("obj", new_depth, offset, path, record, PHASE_EXPECT_MEMBER)
        else:
            frame = Frame("arr", new_depth, offset, path, None, PHASE_EXPECT_VALUE)
        self.frames.append(frame)

    def _attach_value(self, descriptor: dict[str, Any]) -> None:
        if not self.frames:
            return
        parent = self.frames[-1]
        if parent.kind == "obj":
            key = parent.pending_key
            if key is not None:
                key.update(descriptor)
                parent.pending_key = None
            parent.phase = PHASE_AFTER_VALUE
        else:
            parent.elem_count += 1
            parent.phase = PHASE_AFTER_VALUE

    def _close_container(self, end_offset: int) -> None:
        frame = self.frames.pop()
        if frame.kind == "obj" and frame.record is not None:
            frame.record["end"] = end_offset
            adjudicate_object_keys(frame.record, self.strategy)
            self.sink.on_object(frame.record)
            descriptor = {
                "value_kind": "object", "value": None, "number_text": None,
                "value_start": frame.start, "value_end": end_offset,
                "value_ref": frame.record["object_id"],
            }
        elif frame.kind == "obj" and self.lean:
            dropped = sum(count - 1 for count in frame.name_counts.values() if count >= 2)
            self.sink.on_object({"keys": [None] * frame.key_count, "_dropped": dropped})
            descriptor = {
                "value_kind": "object", "value": None, "number_text": None,
                "value_start": frame.start, "value_end": end_offset, "value_ref": None,
            }
        else:
            descriptor = {
                "value_kind": "array", "value": None, "number_text": None,
                "value_start": frame.start, "value_end": end_offset, "value_ref": None,
            }

        if not self.frames:
            self.sink.on_top(make_top_outcome(
                seq=self.current_top_seq,
                object_id=frame.record["object_id"] if frame.record is not None else None,
                start=frame.start, end=end_offset, status="accepted",
            ))
            self.current_top_seq = None
            self.current_top_id = None
            return
        self._attach_value(descriptor)

    def _unexpected(self, byte: int, offset: int, expected: str) -> None:
        # 核验报文均为合法 JSON；异常输入也只记错误而不抛出。
        self.sink.on_error(make_error(
            category="UNEXPECTED_TOKEN", start=offset, end=offset + 1,
            seq=self.current_top_seq,
            message=f"unexpected byte 0x{byte:02x} at {offset}, expected {expected}",
        ))

    # ----------------------------------------------------- depth recovery

    def _reject_depth(self, parent: Frame, violation_at: int, depth: int, open_byte: int) -> None:
        top_frame = self.frames[0]
        top_start = top_frame.start
        error = make_error(
            category=config.DEPTH_ERROR_CATEGORY,
            start=top_start, top_start=top_start,
            violation_at=violation_at, depth=depth, limit=self.max_depth,
            seq=self.current_top_seq,
            message=depth_exceeded_message(top_start, violation_at, depth, self.max_depth),
        )
        self.rec_error = error
        self.recovering = True
        # 恢复栈包含当前所有未闭合祖先容器 + 触发违规的开括号
        self.rec_stack = [
            OBJECT_OPEN if frame.kind == "obj" else ARRAY_OPEN for frame in self.frames
        ]
        if open_byte in (OBJECT_OPEN, ARRAY_OPEN):
            self.rec_stack.append(open_byte)
        self.rec_in_string = False
        self.rec_escaped = False
        self.frames = []
        self._reset_lexical()
        self.current_top_seq = None
        self.current_top_id = None

    def _recovery_step(self, byte: int, offset: int) -> None:
        if self.rec_in_string:
            if self.rec_escaped:
                self.rec_escaped = False
            elif byte == BACKSLASH:
                self.rec_escaped = True
            elif byte == QUOTE:
                self.rec_in_string = False
            return
        if byte == QUOTE:
            self.rec_in_string = True
            return
        if byte in (OBJECT_OPEN, ARRAY_OPEN):
            self.rec_stack.append(byte)
            return
        if byte in (OBJECT_CLOSE, ARRAY_CLOSE):
            if self.rec_stack:
                self.rec_stack.pop()
            if not self.rec_stack:
                end = offset + 1
                error = self.rec_error
                if error is not None:
                    error["end"] = end
                    self.sink.on_error(error)
                    self.sink.on_top(make_top_outcome(
                        seq=error["seq"], object_id=None,
                        start=error["top_start"], end=end,
                        status="rejected", category=config.DEPTH_ERROR_CATEGORY,
                    ))
                self._reset_recovery()

    def _reset_recovery(self) -> None:
        self.recovering = False
        self.rec_stack = []
        self.rec_in_string = False
        self.rec_escaped = False
        self.rec_error = None


def run_kernel_bytes(data, chunks=None, *, max_depth=config.MAX_NESTING_DEPTH,
                     strategy=config.DUPLICATE_KEY_STRATEGY, sink=None):
    """用给定块区间迭代器投喂内核；chunks 为 ``(start,end)`` 区间可迭代对象。"""
    kernel = StreamKernel(max_depth=max_depth, strategy=strategy, sink=sink)
    if chunks is None:
        kernel.feed(data)
    else:
        for start, end in chunks:
            kernel.feed(data[start:end])
    kernel.finish()
    if sink is None:
        sink = kernel.sink
    return getattr(sink, "result", None), kernel
