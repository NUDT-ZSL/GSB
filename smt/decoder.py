"""单调短语柱搜索解码器与独立穷举参考解码器。

柱搜索状态：已覆盖源位置（单调解码下即整数边界 ``coverage``）、
目标词序列与累计分数分量。扩展时按
``w_tm*TM + w_lm*LM - pp*短语数 - wp*目标词数`` 加权，逐柱剪枝。

参考解码器独立枚举所有切分 × 所有译文组合并完整打分，用于验收时
与柱搜索的 n-best 做确定性比对。
"""

import math
from dataclasses import dataclass, field

from .errors import E_DECODE_FAILED, ErrorCollector
from .langmodel import EOS, LanguageModel
from .phrasetable import PhraseTable
from .segment import (
    PhraseOption,
    build_position_options,
    greedy_fallback_segmentation,
)

DEFAULT_OOV_PENALTY = -10.0


@dataclass(frozen=True)
class DecoderConfig:
    beam_size: int = 5
    nbest: int = 3
    max_phrase_len: int = 5
    weight_tm: float = 1.0
    weight_lm: float = 1.0
    phrase_penalty: float = 0.5
    word_penalty: float = 0.1
    oov_penalty: float = DEFAULT_OOV_PENALTY


@dataclass
class Hypothesis:
    coverage: int
    target: tuple[str, ...]
    tm_score: float
    lm_score: float
    oov_score: float
    phrase_count: int
    word_count: int
    trace: list[PhraseOption] = field(default_factory=list)

    def total(self, config: DecoderConfig) -> float:
        return (
            config.weight_tm * self.tm_score
            + config.weight_lm * self.lm_score
            + self.oov_score
            - config.phrase_penalty * self.phrase_count
            - config.word_penalty * self.word_count
        )

    def key(self) -> tuple:
        return (self.coverage, self.target)


@dataclass
class Candidate:
    translation: str
    total_score: float
    tm_score: float
    lm_score: float
    oov_score: float
    phrase_penalty_total: float
    word_penalty_total: float
    segmentation: list[dict]
    alignment: list[dict]
    coverage_ratio: float
    oov_fragments: list[dict]


def _option_tm_logprob(option: PhraseOption) -> float:
    if option.is_oov or option.table_probability is None:
        return 0.0
    return math.log(option.table_probability)


def _render_trace(
    trace: list[PhraseOption], source_len: int
) -> tuple[list[dict], list[dict], list[dict], float]:
    segmentation: list[dict] = []
    alignment_rows: list[dict] = []
    oov_rows: list[dict] = []
    covered = 0
    for index, option in enumerate(trace):
        src_start, src_end = option.src_span
        row = {
            "step": index,
            "source": list(option.source),
            "target": list(option.target),
            "src_positions": [src_start, src_end],
            "tgt_positions": None,
            "fallback": option.fallback,
            "is_oov": option.is_oov,
            "table_probability": option.table_probability,
            "evidence_sids": list(option.sids),
            "evidence_edges": [list(edge) for edge in option.edges],
        }
        segmentation.append(row)
        if not option.is_oov:
            covered += len(option.source)
        else:
            oov_rows.append(
                {
                    "source": list(option.source),
                    "fallback": option.fallback,
                    "src_positions": [src_start, src_end],
                }
            )
        alignment_rows.append(
            {
                "step": index,
                "src_span": [src_start, src_end],
                "src_tokens": list(option.source),
                "tgt_tokens": list(option.target),
                "is_oov": option.is_oov,
                "fallback": option.fallback,
                "evidence_sids": list(option.sids),
                "evidence_edges": [list(edge) for edge in option.edges],
            }
        )
    return segmentation, alignment_rows, oov_rows, covered / max(1, source_len)


def _finalize(
    hyp: Hypothesis,
    config: DecoderConfig,
    model: LanguageModel,
    source_len: int,
) -> Candidate:
    eos_logprob = model.log_prob(EOS, hyp.target[-(model.order - 1):] if model.order > 1 else ())
    final_lm = hyp.lm_score + eos_logprob
    target = hyp.target
    segmentation, alignment_rows, oov_rows, coverage_ratio = _render_trace(
        hyp.trace, source_len
    )
    tgt_cursor = 0
    for row, option in zip(segmentation, hyp.trace):
        row["tgt_positions"] = [tgt_cursor, tgt_cursor + len(option.target) - 1]
        tgt_cursor += len(option.target)
    scored = Hypothesis(
        coverage=hyp.coverage,
        target=hyp.target,
        tm_score=hyp.tm_score,
        lm_score=final_lm,
        oov_score=hyp.oov_score,
        phrase_count=hyp.phrase_count,
        word_count=hyp.word_count,
        trace=hyp.trace,
    )
    return Candidate(
        translation=" ".join(target),
        total_score=scored.total(config),
        tm_score=hyp.tm_score,
        lm_score=final_lm,
        oov_score=hyp.oov_score,
        phrase_penalty_total=config.phrase_penalty * hyp.phrase_count,
        word_penalty_total=config.word_penalty * hyp.word_count,
        segmentation=segmentation,
        alignment=alignment_rows,
        coverage_ratio=coverage_ratio,
        oov_fragments=oov_rows,
    )


def _expand(
    hyp: Hypothesis,
    option: PhraseOption,
    config: DecoderConfig,
    model: LanguageModel,
) -> Hypothesis:
    lm_increment = model.score_extension(hyp.target, option.target)
    tm_increment = _option_tm_logprob(option)
    oov_increment = config.oov_penalty if option.is_oov else 0.0
    return Hypothesis(
        coverage=option.src_span[1] + 1,
        target=hyp.target + option.target,
        tm_score=hyp.tm_score + tm_increment,
        lm_score=hyp.lm_score + lm_increment,
        oov_score=hyp.oov_score + oov_increment,
        phrase_count=hyp.phrase_count + 1,
        word_count=hyp.word_count + len(option.target),
        trace=hyp.trace + [option],
    )


def _sort_key(hyp: Hypothesis, config: DecoderConfig) -> tuple:
    return (
        -hyp.total(config),
        tuple(0 if not option.is_oov else (1 if option.fallback == "token" else 2)
              for option in hyp.trace),
        hyp.target,
        tuple(option.src_span for option in hyp.trace),
        tuple(option.fallback for option in hyp.trace),
    )


def beam_search(
    tokens: tuple[str, ...],
    table: PhraseTable,
    model: LanguageModel,
    config: DecoderConfig,
) -> list[Candidate]:
    """单调柱搜索；返回按总分降序、确定性次序排列的 n-best。"""
    options_by_start = build_position_options(
        tokens, table, max_phrase_len=config.max_phrase_len
    )
    beams: dict[int, dict[tuple, Hypothesis]] = {
        0: {(): Hypothesis(0, (), 0.0, 0.0, 0.0, 0, 0, [])}
    }
    for coverage in range(len(tokens)):
        beam = beams.get(coverage)
        if not beam:
            continue
        ranked = sorted(beam.values(), key=lambda hyp: _sort_key(hyp, config))[
            : config.beam_size
        ]
        for hyp in ranked:
            for option in options_by_start[coverage]:
                new_hyp = _expand(hyp, option, config, model)
                target_beam = beams.setdefault(new_hyp.coverage, {})
                existing = target_beam.get(new_hyp.key())
                if existing is None or new_hyp.total(config) > existing.total(config):
                    target_beam[new_hyp.key()] = new_hyp

    final_beam = beams.get(len(tokens))
    if not final_beam:
        return []
    deduped: dict[str, Candidate] = {}
    # 先补 EOS 语言模型分并 finalize，再按最终总分排序；
    # 中途柱分数不含 EOS，不能直接用作最终 n-best 次序。
    finished = [
        _finalize(hyp, config, model, len(tokens))
        for hyp in final_beam.values()
    ]
    finished.sort(
        key=lambda candidate: (
            -candidate.total_score,
            tuple(
                0 if not row["is_oov"] else (1 if row["fallback"] == "token" else 2)
                for row in candidate.segmentation
            ),
            candidate.translation,
        )
    )
    for candidate in finished:
        if candidate.translation not in deduped:
            deduped[candidate.translation] = candidate
    return list(deduped.values())[: config.nbest]


def reference_decode(
    tokens: tuple[str, ...],
    table: PhraseTable,
    model: LanguageModel,
    config: DecoderConfig,
) -> list[Candidate]:
    """独立穷举参考解码：枚举全部完整切分路径的全部选项组合。"""
    options_by_start = build_position_options(
        tokens, table, max_phrase_len=config.max_phrase_len
    )
    paths: list[list[PhraseOption]] = [[]]
    frontier: list[tuple[int, list[PhraseOption]]] = [(0, [])]
    complete: list[list[PhraseOption]] = []
    while frontier:
        coverage, trace = frontier.pop()
        if coverage == len(tokens):
            complete.append(trace)
            continue
        for option in options_by_start[coverage]:
            frontier.append((option.src_span[1] + 1, trace + [option]))
    if not complete:
        return []
    complete.sort(key=lambda path: [(o.src_span, o.fallback, o.target) for o in path])

    candidates: dict[str, Candidate] = {}
    for path in complete:
        hyp = Hypothesis(0, (), 0.0, 0.0, 0.0, 0, 0, [])
        for option in path:
            hyp = _expand(hyp, option, config, model)
        candidate = _finalize(hyp, config, model, len(tokens))
        existing = candidates.get(candidate.translation)
        if existing is None or candidate.total_score > existing.total_score:
            candidates[candidate.translation] = candidate
    ordered = sorted(
        candidates.values(),
        key=lambda cand: (
            -cand.total_score,
            tuple(
                0 if not row["is_oov"] else (1 if row["fallback"] == "token" else 2)
                for row in cand.segmentation
            ),
            cand.translation,
        ),
    )
    return ordered[: config.nbest]


def decode_sentence(
    tokens: tuple[str, ...],
    table: PhraseTable,
    model: LanguageModel,
    config: DecoderConfig,
    errors: ErrorCollector,
    *,
    sid: int,
) -> dict:
    """单句解码，失败时回退到贪心保底路径；再失败则记录 E5001。"""
    if not tokens:
        errors.add(E_DECODE_FAILED, f"句 {sid} 为空句，无法解码", sid=sid)
        return {"sid": sid, "status": "failed", "reason": "empty sentence", "candidates": []}
    try:
        candidates = beam_search(tokens, table, model, config)
        if not candidates:
            fallback = greedy_fallback_segmentation(
                tokens, table, max_phrase_len=config.max_phrase_len
            )
            hyp = Hypothesis(0, (), 0.0, 0.0, 0.0, 0, 0, [])
            for option in fallback.options:
                hyp = _expand(hyp, option, config, model)
            candidates = [_finalize(hyp, config, model, len(tokens))]
            errors.add(
                E_DECODE_FAILED,
                f"句 {sid} 柱搜索无完整路径，已使用贪心回退切分",
                sid=sid,
                severity="warning",
            )
    except Exception as exc:  # 单句失败不影响后续句子
        errors.add(E_DECODE_FAILED, f"句 {sid} 解码异常: {exc}", sid=sid)
        return {
            "sid": sid,
            "status": "failed",
            "reason": f"decoder exception: {exc}",
            "candidates": [],
        }

    has_oov = any(candidate.oov_fragments for candidate in candidates)
    status = "partial" if has_oov else "success"
    best = candidates[0]
    return {
        "sid": sid,
        "status": status,
        "source": list(tokens),
        "legality": _legality_check(tokens, best),
        "phrase_coverage": best.coverage_ratio,
        "oov_fragments": best.oov_fragments,
        "candidates": [_candidate_to_dict(candidate) for candidate in candidates],
    }


def _legality_check(tokens: tuple[str, ...], candidate: Candidate) -> dict:
    covered = sum(
        row["src_positions"][1] - row["src_positions"][0] + 1
        for row in candidate.segmentation
    )
    target_tokens = candidate.translation.split()
    return {
        "source_positions_complete": covered == len(tokens),
        "non_empty_translation": bool(target_tokens),
        "no_duplicate_source_span": len(
            {tuple(row["src_positions"]) for row in candidate.segmentation}
        )
        == len(candidate.segmentation),
    }


def _candidate_to_dict(candidate: Candidate) -> dict:
    return {
        "translation": candidate.translation,
        "total_score": candidate.total_score,
        "tm_score": candidate.tm_score,
        "lm_score": candidate.lm_score,
        "oov_score": candidate.oov_score,
        "phrase_penalty": candidate.phrase_penalty_total,
        "word_penalty": candidate.word_penalty_total,
        "segmentation": candidate.segmentation,
        "alignment": candidate.alignment,
        "coverage_ratio": candidate.coverage_ratio,
        "oov_fragments": candidate.oov_fragments,
    }
