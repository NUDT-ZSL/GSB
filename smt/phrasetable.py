"""对齐一致性短语抽取、短语翻译概率估计与增量更新。

抽取规则（Koehn/Och/Neubig 教材中的短语一致性原则）：
  对源区间 [i1, i2]，令 T 为该区间内源词对齐到的全部目标位置；
  仅当 T 中每个目标位置的对齐源词都落在 [i1, i2] 内时，源区间才是
  “对齐一致”的；再把两端未对齐的目标词纳入，得到最小一致目标区间
  [j1, j2]，并枚举其所有仍保持一致的扩展。跨对齐边的碎片因此被排除。

句级跳过（可见原因）：
  E1002 句长悬殊；E1003 对齐稀疏；E1006 缺对齐；E1009 抽不出短语。
"""

from dataclasses import dataclass, field

from .corpus import Alignment, ParallelPair
from .errors import (
    E_DUPLICATE_PAIR,
    E_LENGTH_MISMATCH,
    E_NO_PHRASE_EXTRACTED,
    E_SPARSE_ALIGNMENT,
    ErrorCollector,
    SEVERITY_INFO,
    SEVERITY_WARNING,
)


@dataclass(frozen=True)
class ExtractionConfig:
    max_phrase_len: int = 5
    max_length_ratio: float = 3.0
    min_alignment_coverage: float = 0.5


@dataclass(frozen=True)
class RawPhrase:
    """单句抽取的一条原始短语对。"""

    sid: int
    source: tuple[str, ...]
    target: tuple[str, ...]
    src_span: tuple[int, int]
    tgt_span: tuple[int, int]
    edges: tuple[tuple[int, int], ...]


@dataclass
class PhraseEntry:
    """聚合后的短语表记录。"""

    source: tuple[str, ...]
    target: tuple[str, ...]
    count: int
    probability: float
    sids: list[int] = field(default_factory=list)
    edges: list[tuple[int, int]] = field(default_factory=list)

    def key(self) -> tuple[tuple[str, ...], tuple[str, ...]]:
        return (self.source, self.target)

    def to_dict(self) -> dict:
        return {
            "source": list(self.source),
            "target": list(self.target),
            "probability": self.probability,
            "count": self.count,
            "sids": list(self.sids),
            "edges": [list(edge) for edge in self.edges],
        }


def _skip_sentence(
    pair: ParallelPair,
    alignment: Alignment | None,
    config: ExtractionConfig,
    errors: ErrorCollector,
) -> bool:
    src_len, tgt_len = len(pair.source), len(pair.target)
    longer = max(src_len, tgt_len)
    shorter = max(1, min(src_len, tgt_len))
    if longer / shorter > config.max_length_ratio:
        errors.add(
            E_LENGTH_MISMATCH,
            (
                f"句 {pair.sid} 句长悬殊（源 {src_len} 词 / 目标 {tgt_len} 词，"
                f"比值 {longer / shorter:.2f} > {config.max_length_ratio}），跳过抽取"
            ),
            line_no=pair.line_no,
            sid=pair.sid,
            severity=SEVERITY_WARNING,
        )
        return True
    if alignment is None:
        return True
    if not alignment.pairs:
        errors.add(
            E_SPARSE_ALIGNMENT,
            f"句 {pair.sid} 没有任何有效对齐点，跳过抽取",
            line_no=pair.line_no,
            sid=pair.sid,
            severity=SEVERITY_WARNING,
        )
        return True
    covered_src = {src for src, _ in alignment.pairs}
    coverage = len(covered_src) / src_len
    if coverage < config.min_alignment_coverage:
        errors.add(
            E_SPARSE_ALIGNMENT,
            (
                f"句 {pair.sid} 对齐稀疏（源词覆盖率 "
                f"{coverage:.2f} < {config.min_alignment_coverage}），跳过抽取"
            ),
            line_no=pair.line_no,
            sid=pair.sid,
            severity=SEVERITY_WARNING,
        )
        return True
    return False


def extract_from_sentence(
    pair: ParallelPair,
    alignment: Alignment,
    config: ExtractionConfig,
) -> list[RawPhrase]:
    """对单句执行对齐一致性短语抽取，结果按 (源区间, 目标区间) 排序。"""
    src_len, tgt_len = len(pair.source), len(pair.target)
    src_to_tgt: dict[int, set[int]] = {i: set() for i in range(src_len)}
    tgt_to_src: dict[int, set[int]] = {j: set() for j in range(tgt_len)}
    for src_idx, tgt_idx in alignment.pairs:
        src_to_tgt[src_idx].add(tgt_idx)
        tgt_to_src[tgt_idx].add(src_idx)

    unaligned_tgt = [j for j in range(tgt_len) if not tgt_to_src[j]]
    raw: list[RawPhrase] = []
    seen: set[tuple[tuple[int, int], tuple[int, int]]] = set()

    for i1 in range(src_len):
        for i2 in range(i1, min(src_len, i1 + config.max_phrase_len)):
            aligned_targets: set[int] = set()
            for i in range(i1, i2 + 1):
                aligned_targets.update(src_to_tgt[i])
            if not aligned_targets:
                continue
            if any(
                any(src < i1 or src > i2 for src in tgt_to_src[j])
                for j in aligned_targets
            ):
                continue
            min_j = min(aligned_targets)
            max_j = max(aligned_targets)

            # 纳入相邻的未对齐目标词：向左/向右扩展到最远仍保持一致的位置
            j1 = min_j
            while j1 - 1 in unaligned_tgt:
                j1 -= 1
            j2 = max_j
            while j2 + 1 in unaligned_tgt:
                j2 += 1

            for ej1 in range(j1, min_j + 1):
                for ej2 in range(max_j, j2 + 1):
                    if ej2 - ej1 + 1 > config.max_phrase_len:
                        continue
                    span_key = ((i1, i2), (ej1, ej2))
                    if span_key in seen:
                        continue
                    seen.add(span_key)
                    edge_tuple = tuple(
                        sorted(
                            (src, tgt)
                            for src, tgt in alignment.pairs
                            if i1 <= src <= i2 and ej1 <= tgt <= ej2
                        )
                    )
                    raw.append(
                        RawPhrase(
                            sid=pair.sid,
                            source=pair.source[i1 : i2 + 1],
                            target=pair.target[ej1 : ej2 + 1],
                            src_span=(i1, i2),
                            tgt_span=(ej1, ej2),
                            edges=edge_tuple,
                        )
                    )
    raw.sort(key=lambda item: (item.src_span, item.tgt_span))
    return raw


class PhraseTable:
    """短语表：保存每句原始抽取结果并聚合翻译概率。"""

    def __init__(self, config: ExtractionConfig | None = None) -> None:
        self.config = config or ExtractionConfig()
        self.raw_by_sid: dict[int, list[RawPhrase]] = {}
        self.entries: dict[
            tuple[tuple[str, ...], tuple[str, ...]], PhraseEntry
        ] = {}

    def build(
        self,
        pairs: list[ParallelPair],
        alignments: dict[int, Alignment],
        errors: ErrorCollector,
    ) -> None:
        for pair in pairs:
            alignment = alignments.get(pair.sid)
            if _skip_sentence(pair, alignment, self.config, errors):
                continue
            raw = extract_from_sentence(pair, alignment, self.config)
            if not raw:
                errors.add(
                    E_NO_PHRASE_EXTRACTED,
                    f"句 {pair.sid} 未抽取出任何对齐一致短语，跳过",
                    line_no=pair.line_no,
                    sid=pair.sid,
                    severity=SEVERITY_WARNING,
                )
                continue
            self.raw_by_sid[pair.sid] = raw
        self._rebuild_aggregates(errors)

    def update_sentences(
        self,
        pairs: list[ParallelPair],
        alignments: dict[int, Alignment],
        errors: ErrorCollector,
    ) -> set[tuple[str, ...]]:
        """增量更新：仅重算给定 sid 的原始短语，再重建聚合计数。

        返回受影响的源短语集合（用于快照版本说明）。
        """
        affected: set[tuple[str, ...]] = set()
        previous_sources = {
            phrase.source for raw in self.raw_by_sid.values() for phrase in raw
        }
        for pair in pairs:
            alignment = alignments.get(pair.sid)
            self.raw_by_sid.pop(pair.sid, None)
            if _skip_sentence(pair, alignment, self.config, errors):
                continue
            raw = extract_from_sentence(pair, alignment, self.config)
            if not raw:
                errors.add(
                    E_NO_PHRASE_EXTRACTED,
                    f"句 {pair.sid} 未抽取出任何对齐一致短语，跳过",
                    line_no=pair.line_no,
                    sid=pair.sid,
                    severity=SEVERITY_WARNING,
                )
                continue
            self.raw_by_sid[pair.sid] = raw
        new_sources = {
            phrase.source for raw in self.raw_by_sid.values() for phrase in raw
        }
        affected = previous_sources | new_sources
        self._rebuild_aggregates(errors)
        return affected

    def _rebuild_aggregates(self, errors: ErrorCollector | None = None) -> None:
        counts: dict[
            tuple[tuple[str, ...], tuple[str, ...]],
            dict[str, object],
        ] = {}
        for sid in sorted(self.raw_by_sid):
            for phrase in self.raw_by_sid[sid]:
                key = (phrase.source, phrase.target)
                bucket = counts.get(key)
                if bucket is None:
                    bucket = {"count": 0, "sids": [], "edges": set()}
                    counts[key] = bucket
                bucket["count"] = int(bucket["count"]) + 1
                if sid not in bucket["sids"]:
                    bucket["sids"].append(sid)
                bucket["edges"].update(phrase.edges)

        if errors is not None:
            repeated = sorted(
                (key, int(bucket["count"]))
                for key, bucket in counts.items()
                if int(bucket["count"]) > 1
            )
            for (source, target), count in repeated:
                errors.add(
                    E_DUPLICATE_PAIR,
                    (
                        f"重复短语对 {' '.join(source)!r} -> {' '.join(target)!r} "
                        f"在语料中出现 {count} 次，已聚合计数并去重"
                    ),
                    severity=SEVERITY_INFO,
                )

        source_totals: dict[tuple[str, ...], int] = {}
        for (source, _), bucket in counts.items():
            source_totals[source] = source_totals.get(source, 0) + int(bucket["count"])

        entries: dict[
            tuple[tuple[str, ...], tuple[str, ...]], PhraseEntry
        ] = {}
        for (source, target), bucket in counts.items():
            count = int(bucket["count"])
            entries[(source, target)] = PhraseEntry(
                source=source,
                target=target,
                count=count,
                probability=count / source_totals[source],
                sids=sorted(bucket["sids"]),
                edges=sorted(bucket["edges"]),
            )
        self.entries = entries

    def lookup(self, source: tuple[str, ...]) -> list[PhraseEntry]:
        """返回某源短语的全部目标译文，按概率降序、目标词升序确定排列。"""
        matches = [
            entry
            for (src, _), entry in self.entries.items()
            if src == source
        ]
        matches.sort(key=lambda entry: (-entry.probability, entry.target))
        return matches

    def sources(self) -> set[tuple[str, ...]]:
        return {source for source, _ in self.entries}

    def size(self) -> int:
        return len(self.entries)

    def to_records(self) -> list[dict]:
        return [self.entries[key].to_dict() for key in sorted(self.entries)]

    def raw_to_jsonable(self) -> dict[str, list[dict]]:
        return {
            str(sid): [
                {
                    "source": list(phrase.source),
                    "target": list(phrase.target),
                    "src_span": list(phrase.src_span),
                    "tgt_span": list(phrase.tgt_span),
                    "edges": [list(edge) for edge in phrase.edges],
                }
                for phrase in self.raw_by_sid[sid]
            ]
            for sid in sorted(self.raw_by_sid)
        }
