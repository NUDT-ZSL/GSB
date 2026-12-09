"""JSON 字符串转义 / UTF-8 多字节还原与数字 token 解码（仅标准库）。

这里的解码同时接受两类键名写法，且二者还原到同一个 Python 字符串：

- 原始 UTF-8 多字节字符，例如 ``"化学需氧量"``；
- JSON 转义形式，例如 ``"\\u5316\\u5b66\\u9700\\u6c27\\u91cf"``，
  以及 ``"水\\u6e29"`` 这种原始字节与 \\u 转义混用的形式。

函数对“跨块截断的不完整序列”也保持不抛异常（截断边界用替换字符兜底），
正常报文的还原结果与整块参考逐字符相同。
"""

from __future__ import annotations

import unicodedata

_SIMPLE_ESCAPES = {
    ord('"'): '"',
    ord("\\"): "\\",
    ord("/"): "/",
    ord("b"): "\b",
    ord("f"): "\f",
    ord("n"): "\n",
    ord("r"): "\r",
    ord("t"): "\t",
}

_HEX = "0123456789abcdefABCDEF"


def _hex4(raw: bytes, i: int) -> int | None:
    if i + 4 > len(raw):
        return None
    text = raw[i:i + 4].decode("ascii", errors="replace")
    if any(ch not in _HEX for ch in text):
        return None
    return int(text, 16)


def decode_json_string(raw: bytes) -> str:
    """解码 JSON 字符串**内容**字节（不含两侧引号）。

    普通字节按原始 UTF-8 透传；``\\uXXXX`` 与代理对还原为码点后再以 UTF-8
    并入结果缓冲，因此原始多字节与转义写法得到逐字符相同的字符串。
    """
    out = bytearray()
    i = 0
    n = len(raw)
    while i < n:
        byte = raw[i]
        if byte != 0x5C:  # 反斜杠
            # 收集一段普通 UTF-8 字节，直到下一个转义或末尾
            j = i
            while j < n and raw[j] != 0x5C:
                j += 1
            out.extend(raw[i:j])
            i = j
            continue
        # 遇到转义引导符 '\\'
        if i + 1 >= n:
            # 末尾孤立反斜杠（截断场景），原样保留
            out.append(0x5C)
            i += 1
            continue
        esc = raw[i + 1]
        if esc == ord("u"):
            cp = _hex4(raw, i + 2)
            if cp is None:
                # 不完整或非法 \\u 转义（截断在转义中间）：保留原始字节
                out.extend(raw[i:i + 2])
                i += 2
                continue
            i += 6  # 跳过 \uXXXX
            if 0xD800 <= cp <= 0xDBFF and i + 6 <= n and raw[i] == 0x5C and raw[i + 1] == ord("u"):
                low = _hex4(raw, i + 2)
                if low is not None and 0xDC00 <= low <= 0xDFFF:
                    cp = 0x10000 + ((cp - 0xD800) << 10) + (low - 0xDC00)
                    i += 6
            out.extend(chr(cp).encode("utf-8", errors="replace"))
            continue
        mapped = _SIMPLE_ESCAPES.get(esc)
        if mapped is None:
            # 非法转义，按 JSON 宽松处理：保留反斜杠与原字符
            out.append(0x5C)
            out.append(esc)
        else:
            out.extend(mapped.encode("utf-8"))
        i += 2
    return out.decode("utf-8", errors="replace")


def quote_string(value: str, *, ascii_escape: bool = False) -> bytes:
    """把 Python 字符串编码为带双引号的 JSON key/string token。

    ascii_escape=True 时所有非 ASCII 字符写成 ``\\uXXXX``（BMP 外写代理对）；
    False 时非 ASCII 直接写原始 UTF-8。控制字符始终使用转义。
    """
    out = bytearray(b'"')
    for ch in value:
        code = ord(ch)
        if ch == '"':
            out.extend(b'\\"')
        elif ch == "\\":
            out.extend(b"\\\\")
        elif ch == "\b":
            out.extend(b"\\b")
        elif ch == "\f":
            out.extend(b"\\f")
        elif ch == "\n":
            out.extend(b"\\n")
        elif ch == "\r":
            out.extend(b"\\r")
        elif ch == "\t":
            out.extend(b"\\t")
        elif code < 0x20:
            out.extend(f"\\u{code:04x}".encode("ascii"))
        elif ascii_escape and code >= 0x80:
            if code > 0xFFFF:
                code -= 0x10000
                high = 0xD800 + (code >> 10)
                low = 0xDC00 + (code & 0x3FF)
                out.extend(f"\\u{high:04x}\\u{low:04x}".encode("ascii"))
            else:
                out.extend(f"\\u{code:04x}".encode("ascii"))
        else:
            out.extend(ch.encode("utf-8"))
    out.append(0x22)
    return bytes(out)


def parse_number_token(text: str):
    """把数字 token 文本解码为 int/float；原始文本由账目另行保留。"""
    if any(ch in text for ch in ".-eE"):
        return float(text)
    return int(text)


def normalize_name(name: str) -> str:
    """键名语义归一化（当前策略按逐字符解码结果判定重复；预留 NFKC 口径）。"""
    return unicodedata.normalize("NFC", name)
