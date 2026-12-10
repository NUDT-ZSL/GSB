#!/usr/bin/env python3
"""Independent whole-buffer reference parser for the GSB geometry stream.

The oracle is deliberately separate from the C++ implementation.  It consumes
the finished byte stream in one pass and emits the canonical per-element JSONL
contract used by the acceptance checker.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def is_space(ch: int) -> bool:
    return ch in (0x20, 0x09, 0x0A, 0x0D)


def is_name_start(ch: int) -> bool:
    return (
        (0x41 <= ch <= 0x5A)
        or (0x61 <= ch <= 0x7A)
        or ch in (0x5F, 0x3A)
        or ch >= 0x80
    )


def is_name_char(ch: int) -> bool:
    return (
        is_name_start(ch)
        or (0x30 <= ch <= 0x39)
        or ch in (0x2D, 0x2E)
    )


class DecodeError(ValueError):
    pass


def decode_entities(data: bytes, begin: int, end: int) -> str:
    out = bytearray()
    pos = begin
    while pos < end:
        if data[pos] != 0x26:
            out.append(data[pos])
            pos += 1
            continue
        semi = data.find(b";", pos + 1, end)
        if semi < 0:
            raise DecodeError("unterminated entity")
        name = data[pos + 1 : semi]
        if name == b"amp":
            out.extend(b"&")
        elif name == b"lt":
            out.extend(b"<")
        elif name == b"gt":
            out.extend(b">")
        elif name == b"quot":
            out.extend(b'"')
        elif name == b"apos":
            out.extend(b"'")
        elif name.startswith(b"#"):
            base = 10
            digits = name[1:]
            if digits[:1] in (b"x", b"X"):
                base = 16
                digits = digits[1:]
            cp = int(digits, base)
            out.extend(chr(cp).encode("utf-8"))
        else:
            raise DecodeError(f"unknown entity {name!r}")
        pos = semi + 1
    return out.decode("utf-8")


class Node:
    __slots__ = (
        "name",
        "path",
        "parent_path",
        "start",
        "content_start",
        "end_tag_start",
        "end",
        "self_closing",
        "empty",
        "attrs",
        "text_segments",
        "tail_segments",
        "children",
        "child_counts",
        "ident",
        "has_id",
        "duplicate_id",
        "id_occurrence",
    )

    def __init__(self) -> None:
        self.name = ""
        self.path = ""
        self.parent_path = ""
        self.start = 0
        self.content_start = 0
        self.end_tag_start = 0
        self.end = 0
        self.self_closing = False
        self.empty = False
        self.attrs: list[tuple[str, str]] = []
        self.text_segments: list[tuple[str, str, int, int, bool]] = []
        self.tail_segments: list[tuple[str, str, int, int, bool]] = []
        self.children: list[Node] = []
        self.child_counts: dict[str, int] = {}
        self.ident = ""
        self.has_id = False
        self.duplicate_id = False
        self.id_occurrence = 0


class Parser:
    def __init__(self, data: bytes) -> None:
        self.data = data
        self.size = len(data)

    def skip_space(self, pos: int) -> int:
        while pos < self.size and is_space(self.data[pos]):
            pos += 1
        return pos

    def skip_doctype(self, pos: int) -> int:
        depth = 0
        while pos < self.size:
            ch = self.data[pos]
            if ch == 0x5B:
                depth += 1
            elif ch == 0x5D and depth:
                depth -= 1
            elif ch == 0x3E and depth == 0:
                return pos + 1
            pos += 1
        return pos

    def skip_misc(self, pos: int) -> int:
        if pos == 0 and self.data.startswith(b"\xef\xbb\xbf"):
            pos = 3
        while True:
            pos = self.skip_space(pos)
            if self.data.startswith(b"<?", pos):
                close = self.data.find(b"?>", pos + 2)
                if close < 0:
                    return self.size
                pos = close + 2
                continue
            if self.data.startswith(b"<!--", pos):
                close = self.data.find(b"-->", pos + 4)
                if close < 0:
                    return self.size
                pos = close + 3
                continue
            if self.data.startswith(b"<!", pos):
                pos = self.skip_doctype(pos + 2)
                continue
            return pos

    def parse_name(self, pos: int) -> tuple[str, int]:
        if pos >= self.size or not is_name_start(self.data[pos]):
            raise DecodeError(f"illegal name at {pos}")
        begin = pos
        pos += 1
        while pos < self.size and is_name_char(self.data[pos]):
            pos += 1
        return self.data[begin:pos].decode("utf-8"), pos

    def parse_start(self, pos: int) -> tuple[Node, int]:
        if pos >= self.size or self.data[pos] != 0x3C:
            raise DecodeError(f"expected < at {pos}")
        node = Node()
        node.start = pos
        name, pos = self.parse_name(pos + 1)
        node.name = name
        while True:
            pos = self.skip_space(pos)
            if pos >= self.size:
                raise DecodeError("unterminated start tag")
            if self.data[pos] == 0x3E:
                pos += 1
                break
            if self.data[pos] == 0x2F:
                if pos + 1 >= self.size or self.data[pos + 1] != 0x3E:
                    raise DecodeError("malformed self-closing marker")
                node.self_closing = True
                pos += 2
                break
            attr_name, pos = self.parse_name(pos)
            pos = self.skip_space(pos)
            if pos >= self.size or self.data[pos] != 0x3D:
                raise DecodeError(f"missing = at {pos}")
            pos = self.skip_space(pos + 1)
            if pos >= self.size or self.data[pos] not in (0x22, 0x27):
                raise DecodeError(f"missing attribute quote at {pos}")
            quote = self.data[pos]
            pos += 1
            value_begin = pos
            while pos < self.size and self.data[pos] != quote:
                pos += 1
            if pos >= self.size:
                raise DecodeError("unterminated attribute quote")
            value_end = pos
            value = decode_entities(self.data, value_begin, value_end)
            pos += 1
            node.attrs.append((attr_name, value))
        node.content_start = pos
        if node.self_closing:
            node.end = pos
            node.empty = True
        return node, pos

    def parse_end(self, pos: int) -> tuple[str, int, int]:
        begin = pos
        if not self.data.startswith(b"</", pos):
            raise DecodeError(f"expected </ at {pos}")
        name, pos = self.parse_name(pos + 2)
        pos = self.skip_space(pos)
        if pos >= self.size or self.data[pos] != 0x3E:
            raise DecodeError(f"expected > at {pos}")
        return name, begin, pos + 1

    def append_text(self, node: Node, begin: int, end: int) -> None:
        content = decode_entities(self.data, begin, end)
        if node.children:
            node.children[-1].tail_segments.append(
                ("tail_text", content, begin, end, False)
            )
        else:
            node.text_segments.append(
                ("element_text", content, begin, end, False)
            )

    def append_special(self, node: Node, segment) -> None:
        if node.children:
            category, content, begin, end, cdata = segment
            if cdata:
                category = "tail_text"
            node.children[-1].tail_segments.append(
                (category, content, begin, end, cdata)
            )
        else:
            category, content, begin, end, cdata = segment
            if category != "comment":
                category = "element_text"
            node.text_segments.append((category, content, begin, end, cdata))

    def parse_content(self, node: Node) -> None:
        pos = node.content_start
        while pos < self.size:
            if self.data[pos] != 0x3C:
                next_lt = self.data.find(b"<", pos)
                if next_lt < 0:
                    next_lt = self.size
                self.append_text(node, pos, next_lt)
                pos = next_lt
                continue
            if self.data.startswith(b"<!--", pos):
                close = self.data.find(b"-->", pos + 4)
                if close < 0:
                    raise DecodeError("unterminated comment")
                content = self.data[pos + 4 : close].decode("utf-8")
                self.append_special(node, ("comment", content, pos, close + 3, False))
                pos = close + 3
                continue
            if self.data.startswith(b"<![CDATA[", pos):
                close = self.data.find(b"]]>", pos + 9)
                if close < 0:
                    raise DecodeError("unterminated CDATA")
                content = self.data[pos + 9 : close].decode("utf-8")
                self.append_special(node, ("cdata", content, pos, close + 3, True))
                pos = close + 3
                continue
            if self.data.startswith(b"<?", pos):
                close = self.data.find(b"?>", pos + 2)
                if close < 0:
                    raise DecodeError("unterminated PI")
                pos = close + 2
                continue
            if self.data.startswith(b"<!", pos):
                pos = self.skip_doctype(pos + 2)
                continue
            if self.data.startswith(b"</", pos):
                name, begin, end = self.parse_end(pos)
                if name != node.name:
                    raise DecodeError(
                        f"mismatched close {name} for {node.name} at {begin}"
                    )
                node.end_tag_start = begin
                node.end = end
                if not node.children and not node.text_segments:
                    node.empty = True
                return
            child, pos = self.parse_start(pos)
            if node.children:
                child.parent_path = node.path
                ordinal = node.child_counts.get(child.name, 0) + 1
                node.child_counts[child.name] = ordinal
                child.path = f"{node.path}/{child.name}[{ordinal}]"
            else:
                child.parent_path = node.path
                ordinal = node.child_counts.get(child.name, 0) + 1
                node.child_counts[child.name] = ordinal
                child.path = f"{node.path}/{child.name}[{ordinal}]"
            node.children.append(child)
            if child.self_closing:
                child.empty = True
            else:
                self.parse_content(child)
            pos = child.end
        raise DecodeError(f"unclosed element {node.path}")

    def parse_document(self, pos: int) -> tuple[Node, int]:
        pos = self.skip_misc(pos)
        if pos >= self.size:
            raise DecodeError("missing document")
        root, pos = self.parse_start(pos)
        root.path = "/" + root.name
        if not root.self_closing:
            self.parse_content(root)
            pos = root.end
        return root, pos

    def parse_all(self):
        pos = 0
        doc_index = 0
        while True:
            pos = self.skip_misc(pos)
            if pos >= self.size:
                break
            root, pos = self.parse_document(pos)
            doc_index += 1
            id_map: dict[str, list[Node]] = {}

            def visit(node: Node) -> None:
                for name, value in node.attrs:
                    if name == "id":
                        node.ident = value
                        node.has_id = True
                        id_map.setdefault(value, []).append(node)
                        break
                for child in node.children:
                    visit(child)

            visit(root)
            for nodes in id_map.values():
                if len(nodes) > 1:
                    for occurrence, node in enumerate(nodes, 1):
                        node.duplicate_id = True
                        node.id_occurrence = occurrence
            yield doc_index, root


def segment_json(segment) -> list:
    category, content, begin, end, cdata = segment
    return ["cdata" if cdata else category, content, begin, end, cdata]


def element_json(doc_index: int, node: Node) -> dict:
    text = "".join(
        segment[1] for segment in node.text_segments if segment[0] != "comment"
    )
    tail = "".join(
        segment[1] for segment in node.tail_segments if segment[0] != "comment"
    )
    text_items = [s for s in node.text_segments if s[0] != "comment"]
    tail_items = [s for s in node.tail_segments if s[0] != "comment"]
    if text_items:
        text_range = [
            min(item[2] for item in text_items),
            max(item[3] for item in text_items),
        ]
    else:
        text_range = [
            node.content_start,
            node.end_tag_start if node.end_tag_start else node.end,
        ]
    if tail_items:
        tail_range = [
            min(item[2] for item in tail_items),
            max(item[3] for item in tail_items),
        ]
    else:
        tail_range = [node.end, node.end]
    empty = node.empty or (
        not node.children and not node.text_segments and not node.tail_segments
    )
    return {
        "type": "element",
        "doc": doc_index,
        "path": node.path,
        "name": node.name,
        "id": node.ident,
        "duplicate_id": node.duplicate_id,
        "id_occurrence": node.id_occurrence,
        "empty": empty,
        "self_closing": node.self_closing,
        "start": node.start,
        "end": node.end,
        "text": text,
        "tail": tail,
        "text_range": text_range,
        "tail_range": tail_range,
        "attrs": [[name, value] for name, value in node.attrs],
        "text_segments": [segment_json(s) for s in node.text_segments],
        "tail_segments": [segment_json(s) for s in node.tail_segments],
    }


def emit(root: Node, doc_index: int, output) -> int:
    record = element_json(doc_index, root)
    output.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")))
    output.write("\n")
    count = 1
    for child in root.children:
        count += emit(child, doc_index, output)
    return count


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--summary")
    args = parser.parse_args()
    data = Path(args.input).read_bytes()
    source = Parser(data)
    elements = 0
    documents = 0
    with open(args.out, "w", encoding="utf-8", newline="\n") as output:
        for doc_index, root in source.parse_all():
            documents = doc_index
            elements += emit(root, doc_index, output)
    summary = {
        "bytes": len(data),
        "documents": documents,
        "elements": elements,
    }
    if args.summary:
        Path(args.summary).write_text(
            json.dumps(summary, ensure_ascii=False) + "\n", encoding="utf-8"
        )
    print(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (DecodeError, UnicodeDecodeError) as error:
        print(f"reference oracle: {error}", file=sys.stderr)
        raise SystemExit(1)
