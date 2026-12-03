"""查询词与文献文本的规范化纯函数。

规范化步骤与任务要求一一对应：

1. ``unicodedata.normalize("NFKC", ...)``：全角字母/数字/空格等兼容字符
   归一到半角等价形式（如 ``ＱＵＡＮＴＵＭ`` -> ``QUANTUM``、``\u3000`` -> 空格）。
2. ``str.casefold()``：大小写折叠（比 ``lower`` 更彻底，如 ``ß``）。
3. 空白压缩：所有 Unicode 空白串折叠为单个普通空格并去掉首尾空白。

注意：规范化不会删除词内空格，因此 ``气 候`` 与 ``气候`` 仍是不同的规范化
文本、对应不同缓存键；这是“按规范化查询文本构造键”的严格语义。
"""

from __future__ import annotations

import re
import unicodedata
from typing import List

_WHITESPACE_RE = re.compile(r"\s+", flags=re.UNICODE)


def normalize_text(value: object) -> str:
    """把任意输入规范化为缓存键/匹配使用的标准文本。"""
    if value is None:
        return ""
    text = str(value)
    text = unicodedata.normalize("NFKC", text)
    text = text.casefold()
    text = _WHITESPACE_RE.sub(" ", text).strip()
    return text


def normalize_query(raw_query: object) -> str:
    """查询词规范化入口（与 ``normalize_text`` 相同，命名更贴近业务）。"""
    return normalize_text(raw_query)


def query_terms(normalized_query: str) -> List[str]:
    """把规范化查询切分为匹配词元。

    拉丁/空格分词查询按空白切词（如 ``solar energy`` -> ``['solar', 'energy']``）；
    中日韩无空格短语整体作为一个词元，匹配时使用子串计数，因此
    ``气候`` 可以命中标题/摘要中的 ``气候变迁``。
    """
    text = normalize_text(normalized_query)
    if not text:
        return []
    return [term for term in text.split(" ") if term]


def count_occurrences(haystack_normalized: str, needle: str) -> int:
    """统计 ``needle`` 在已规范化文本中的非重叠出现次数。"""
    if not needle:
        return 0
    return haystack_normalized.count(needle)


def fullwidth_to_halfwidth_demo(text: str) -> str:
    """把 ASCII 可见字符与空格转成全角形式，供生成器构造归一化变体。

    这是样本生成辅助函数；内核自身只做 NFKC 归一，不做反向转换。
    """
    pieces: List[str] = []
    for char in text:
        code = ord(char)
        if 0x21 <= code <= 0x7E:
            pieces.append(chr(code + 0xFEE0))
        elif char == " ":
            pieces.append("\u3000")
        else:
            pieces.append(char)
    return "".join(pieces)
