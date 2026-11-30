"""源句短语切分：全路径枚举 + 未登录片段两级回退。

每个源位置的候选段有三类：
  1. 短语表命中（可能有多个目标译文）；
  2. 词级回退：表中无该词的任何译文时，整词作为未登录短语按原样透传；
  3. 字符级回退：把未登录词拆成单字符，逐字符透传。

动态规划枚举所有完整切分；超过 ``max_segmentations`` 时截断并记录
E3001，但始终保证至少保留一条完整切分（贪心保底路径）。
"""

from dataclasses import dataclass, field

from .errors import (
    E_EMPTY_SENTENCE,
    E_SEG_IMPOSSIBLE,
    E_SEG_OVERFLOW,
    ErrorCollector,
)
from .phrasetable import PhraseEntry, PhraseTable

FALLBACK_TABLE = "table"
FALLBACK_TOKEN = "token"
FALLBACK_CHAR = "char"


@dataclass(frozen=True)
class PhraseOption:
    """单个源片段的一个翻译/回退选项。"""

    src_span: tuple[int, int]
    source: tuple[str, ...]
    target: tuple[str, ...]
    is_oov: bool
    fallback: str
    table_probability: float | None = None
    sids: tuple[int, ...] = ()
    edges: tuple[tuple[int, int], ...] = ()


@dataclass
class Segmentation:
    options: list[PhraseOption]
    oov_fragments: list[tuple[str, str]] = field(default_factory=list)

    @property
    def covered_by_table(self) -> int:
        return sum(
            len(option.source) for option in self.options if not option.is_oov
        )


def _table_options(
    tokens: tuple[str, ...],
    start: int,
    max_phrase_len: int,
    table: PhraseTable,
) -> list[PhraseOption]:
    options: list[PhraseOption] = []
    for end in range(start, min(len(tokens), start + max_phrase_len)):
        source = tokens[start : end + 1]
        entries = table.lookup(source)
        for entry in entries:
            options.append(
                PhraseOption(
                    src_span=(start, end),
                    source=source,
                    target=entry.target,
                    is_oov=False,
                    fallback=FALLBACK_TABLE,
                    table_probability=entry.probability,
                    sids=tuple(entry.sids),
                    edges=tuple(entry.edges),
                )
            )
    return options

def build_position_options(
    tokens: tuple[str, ...],
    table: PhraseTable,
    *,
    max_phrase_len: int = 5,
) -> dict[int, list[PhraseOption]]:
    """返回每个源起始位置可用的全部片段选项（表命中 + 两级回退）。"""
    options_by_start: dict[int, list[PhraseOption]] = {}
    table_sources = table.sources()
    for start, token in enumerate(tokens):
        options = _table_options(tokens, start, max_phrase_len, table)
        word_in_table = any(
            tokens[start : start + 1] == source for source in table_sources
        )
        if not word_in_table:
            char_options = [
                PhraseOption(
                    src_span=(start, start),
                    source=(char,),
                    target=(char,),
                    is_oov=True,
                    fallback=FALLBACK_CHAR,
                )
                for char in token
            ]
            # 确定性次序：表命中 -> 词级回退 -> 字符级回退
            options.append(
                PhraseOption(
                    src_span=(start, start),
                    source=(token,),
                    target=(token,),
                    is_oov=True,
                    fallback=FALLBACK_TOKEN,
                )
            )
            options.extend(char_options)
        options_by_start[start] = options
    return options_by_start


def enumerate_segmentations(
    tokens: tuple[str, ...],
    table: PhraseTable,
    errors: ErrorCollector,
    *,
    sid: int | None = None,
    max_phrase_len: int = 5,
    max_segmentations: int = 10000,
) -> list[Segmentation]:
    """枚举全部完整切分；空句记录 E1007 并返回空列表。"""
    if not tokens:
        errors.add(
            E_EMPTY_SENTENCE,
            "测试句为空，无法切分",
            sid=sid,
        )
        return []
    options_by_start = build_position_options(
        tokens, table, max_phrase_len=max_phrase_len
    )

    # dp[end] 保存覆盖 [0, end) 的切分路径；每条路径用选项索引序列表示
    dp: list[list[list[PhraseOption]]] = [[] for _ in range(len(tokens) + 1)]
    dp[0] = [[]]
    truncated = False
    for end in range(len(tokens)):
        if not dp[end]:
            continue
        for option in options_by_start[end]:
            next_end = option.src_span[1] + 1
            grown = [path + [option] for path in dp[end]]
            if len(dp[next_end]) + len(grown) > max_segmentations:
                truncated = True
                room = max(0, max_segmentations - len(dp[next_end]))
                dp[next_end].extend(grown[:room])
            else:
                dp[next_end].extend(grown)
    if truncated:
        errors.add(
            E_SEG_OVERFLOW,
            (
                f"句 {sid if sid is not None else '?'} 切分数超过上限 "
                f"{max_segmentations}，已截断（保留确定性前缀）"
            ),
            sid=sid,
            severity="warning",
        )
    raw_paths = dp[len(tokens)]
    if not raw_paths:
        errors.add(
            E_SEG_IMPOSSIBLE,
            f"句 {sid if sid is not None else '?'} 无法产生完整切分",
            sid=sid,
        )
        return []

    segmentations: list[Segmentation] = []
    for path in raw_paths:
        oov = [
            (" ".join(option.source), option.fallback)
            for option in path
            if option.is_oov
        ]
        segmentations.append(Segmentation(options=path, oov_fragments=oov))
    segmentations.sort(
        key=lambda seg: [
            (option.src_span, option.fallback, option.target)
            for option in seg.options
        ]
    )
    return segmentations


def greedy_fallback_segmentation(
    tokens: tuple[str, ...],
    table: PhraseTable,
    *,
    max_phrase_len: int = 5,
) -> Segmentation:
    """确定性保底切分：优先最长表命中，否则词级回退。"""
    options: list[PhraseOption] = []
    start = 0
    while start < len(tokens):
        candidates = _table_options(tokens, start, max_phrase_len, table)
        if candidates:
            best = max(
                candidates,
                key=lambda option: (option.src_span[1], -option.table_probability),
            )
            options.append(best)
            start = best.src_span[1] + 1
        else:
            token = tokens[start]
            options.append(
                PhraseOption(
                    src_span=(start, start),
                    source=(token,),
                    target=(token,),
                    is_oov=True,
                    fallback=FALLBACK_TOKEN,
                )
            )
            start += 1
    return Segmentation(
        options=options,
        oov_fragments=[
            (" ".join(option.source), option.fallback)
            for option in options
            if option.is_oov
        ],
    )
