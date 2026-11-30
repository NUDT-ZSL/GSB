"""命令行入口：train / update / decode / crosscheck / pipeline。

全程确定性：不使用任何随机源，--seed 仅写入报告用于复现标注；
所有集合输出均经排序，JSON 使用 sort_keys。
"""

import argparse
import json
import sys

from .decoder import DecoderConfig, decode_sentence, reference_decode, beam_search
from .errors import E_SNAPSHOT_STALE, ErrorCollector
from .langmodel import LanguageModel
from .phrasetable import ExtractionConfig, PhraseTable
from .snapshot import (
    build_snapshot_dict,
    check_freshness,
    compute_fingerprints,
    load_snapshot,
    model_from_snapshot,
    save_snapshot,
    table_from_snapshot,
)
from . import corpus as corpus_io


def _print_errors(errors: ErrorCollector) -> None:
    for record in errors.records:
        print(
            f"[{record.severity.upper():7s}] {record.code} {record.message}",
            file=sys.stderr,
        )


def _train_components(args: argparse.Namespace, errors: ErrorCollector):
    pairs = corpus_io.read_parallel(args.parallel, errors)
    alignments = corpus_io.read_alignments(args.alignment, pairs, errors)
    mono = corpus_io.read_mono(args.mono, errors)
    table = PhraseTable(
        ExtractionConfig(
            max_phrase_len=args.max_phrase_len,
            max_length_ratio=args.max_length_ratio,
            min_alignment_coverage=args.min_alignment_coverage,
        )
    )
    table.build(pairs, alignments, errors)
    model = LanguageModel(order=args.order)
    model.train(mono)
    return pairs, alignments, mono, table, model


def cmd_train(args: argparse.Namespace, errors: ErrorCollector) -> int:
    pairs, _alignments, mono, table, model = _train_components(args, errors)
    fingerprints = compute_fingerprints(args.parallel, args.alignment, args.mono)
    payload = build_snapshot_dict(
        table,
        model,
        fingerprints,
        table_version=1,
        lm_version=1,
    )
    save_snapshot(args.snapshot, payload)
    print("=== 训练完成 ===")
    print(f"平行句对（有效）: {len(pairs)}")
    print(f"单语句子: {len(mono)}")
    print(f"短语表规模（去重短语对）: {table.size()}")
    print(f"语言模型阶数: {model.order}，词表大小: {len(model.vocab)}")
    print(f"训练语料困惑度: {model.perplexity():.6f}")
    print(f"快照已写入: {args.snapshot}（table_version=1, lm_version=1）")
    return 1 if errors.has_errors() else 0


def cmd_update(args: argparse.Namespace, errors: ErrorCollector) -> int:
    payload = load_snapshot(args.snapshot, errors)
    if payload is None:
        return 2
    table = table_from_snapshot(payload)
    model = model_from_snapshot(payload, errors)
    if model is None:
        return 2

    pairs = corpus_io.read_parallel(args.parallel, errors)
    alignments = corpus_io.read_alignments(args.alignment, pairs, errors)
    mono = corpus_io.read_mono(args.mono, errors)

    affected_phrases = table.update_sentences(pairs, alignments, errors)
    previous_mono = list(model.raw_sentences)
    added_mono = mono[len(previous_mono):]
    affected_ngrams = model.append_sentences(added_mono)
    fingerprints = compute_fingerprints(args.parallel, args.alignment, args.mono)
    new_payload = build_snapshot_dict(
        table,
        model,
        fingerprints,
        table_version=int(payload["table_version"]) + 1,
        lm_version=int(payload["lm_version"]) + 1,
    )
    new_payload["update_info"] = {
        "affected_source_phrases": sorted(
            " ".join(phrase) for phrase in affected_phrases
        ),
        "affected_ngram_count": len(affected_ngrams),
    }
    save_snapshot(args.snapshot, new_payload)
    print("=== 增量更新完成 ===")
    print(f"受影响源短语数: {len(affected_phrases)}")
    print(f"受影响 n-gram 数: {len(affected_ngrams)}")
    print(f"短语表规模: {table.size()}")
    print(f"训练语料困惑度: {model.perplexity():.6f}")
    print(
        f"新版本: table_version={new_payload['table_version']}, "
        f"lm_version={new_payload['lm_version']}"
    )
    return 1 if errors.has_errors() else 0


def _load_fresh_snapshot(args: argparse.Namespace, errors: ErrorCollector):
    payload = load_snapshot(args.snapshot, errors)
    if payload is None:
        return None, None, None
    fingerprints = compute_fingerprints(args.parallel, args.alignment, args.mono)
    if not check_freshness(payload, fingerprints, errors):
        return None, None, payload
    table = table_from_snapshot(payload)
    model = model_from_snapshot(payload, errors)
    return table, model, payload


def _decoder_config(args: argparse.Namespace) -> DecoderConfig:
    return DecoderConfig(
        beam_size=args.beam_size,
        nbest=args.nbest,
        max_phrase_len=args.max_phrase_len,
        weight_tm=args.weight_tm,
        weight_lm=args.weight_lm,
        phrase_penalty=args.phrase_penalty,
        word_penalty=args.word_penalty,
        oov_penalty=args.oov_penalty,
    )


def cmd_decode(args: argparse.Namespace, errors: ErrorCollector) -> int:
    table, model, payload = _load_fresh_snapshot(args, errors)
    if table is None or model is None:
        if any(record.code == E_SNAPSHOT_STALE for record in errors.records):
            print("拒绝解码：快照已过期，请先重新训练或更新快照。", file=sys.stderr)
        return 2
    test_sentences = corpus_io.read_test(args.test, errors)
    config = _decoder_config(args)

    results = []
    counters = {"success": 0, "partial": 0, "failed": 0}
    for sid, tokens in enumerate(test_sentences, start=1):
        result = decode_sentence(tokens, table, model, config, errors, sid=sid)
        counters[result["status"]] = counters.get(result["status"], 0) + 1
        results.append(result)

    report = {
        "seed": args.seed,
        "snapshot_versions": {
            "table_version": payload["table_version"],
            "lm_version": payload["lm_version"],
            "schema_version": payload["schema_version"],
        },
        "decoder_config": {
            "beam_size": config.beam_size,
            "nbest": config.nbest,
            "max_phrase_len": config.max_phrase_len,
            "weight_tm": config.weight_tm,
            "weight_lm": config.weight_lm,
            "phrase_penalty": config.phrase_penalty,
            "word_penalty": config.word_penalty,
            "oov_penalty": config.oov_penalty,
            "seed": args.seed,
        },
        "summary": {
            "total": len(test_sentences),
            **counters,
            "phrase_table_size": table.size(),
            "lm_perplexity": model.perplexity(),
        },
        "errors": errors.to_dicts(),
        "sentences": results,
    }
    with open(args.output, "w", encoding="utf-8") as handle:
        json.dump(report, handle, ensure_ascii=False, sort_keys=True, indent=2)
        handle.write("\n")

    print("=== 解码完成 ===")
    print(
        "句数统计: 成功 {success} / 部分成功 {partial} / 失败 {failed} / 总计 {total}".format(
            **counters, total=len(test_sentences)
        )
    )
    print(f"语言模型困惑度: {model.perplexity():.6f}")
    for result in results:
        print(f"\n[句 {result['sid']}] 状态={result['status']} 源句={' '.join(result.get('source', []))}")
        if result["status"] == "failed":
            print(f"  失败原因: {result.get('reason')}")
            continue
        print(f"  短语覆盖率: {result['phrase_coverage']:.2f} 未登录: {result['oov_fragments']}")
        for rank, candidate in enumerate(result["candidates"], start=1):
            print(
                f"  #{rank} {candidate['translation']} | "
                f"total={candidate['total_score']:.4f} "
                f"tm={candidate['tm_score']:.4f} lm={candidate['lm_score']:.4f} "
                f"oov={candidate['oov_score']:.4f}"
            )
    print(f"\n详细报告: {args.output}")
    if counters["failed"]:
        return 1
    return 0


def cmd_crosscheck(args: argparse.Namespace, errors: ErrorCollector) -> int:
    table, model, _payload = _load_fresh_snapshot(args, errors)
    if table is None or model is None:
        return 2
    test_sentences = corpus_io.read_test(args.test, errors)
    config = _decoder_config(args)
    mismatches = []
    for sid, tokens in enumerate(test_sentences, start=1):
        if not tokens:
            continue
        beam = beam_search(tokens, table, model, config)
        reference = reference_decode(tokens, table, model, config)
        beam_nbest = [(c.translation, round(c.total_score, 10)) for c in beam]
        ref_nbest = [(c.translation, round(c.total_score, 10)) for c in reference]
        if beam_nbest != ref_nbest:
            mismatches.append(
                {
                    "sid": sid,
                    "beam": beam_nbest,
                    "reference": ref_nbest,
                }
            )
    report = {
        "checked": sum(1 for tokens in test_sentences if tokens),
        "mismatches": mismatches,
        "passed": not mismatches,
    }
    with open(args.output, "w", encoding="utf-8") as handle:
        json.dump(report, handle, ensure_ascii=False, sort_keys=True, indent=2)
        handle.write("\n")
    print("=== 参考解码器交叉比对 ===")
    print(f"比对句数: {report['checked']}，不一致: {len(mismatches)}")
    if mismatches:
        for item in mismatches:
            print(f"  句 {item['sid']} 不一致: {item}", file=sys.stderr)
        return 1
    print("全部 n-best 译文与分数一致。")
    return 0


def cmd_pipeline(args: argparse.Namespace, errors: ErrorCollector) -> int:
    rc_train = cmd_train(args, errors)
    if rc_train == 2:
        return 2
    rc_decode = cmd_decode(args, errors)
    rc_check = cmd_crosscheck(args, errors)
    return max(rc_decode, rc_check, 1 if errors.has_errors() else 0)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m smt.cli",
        description="离线确定性短语统计翻译基线（纯标准库）",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    def add_common(p: argparse.ArgumentParser) -> None:
        p.add_argument("--parallel", required=True)
        p.add_argument("--alignment", required=True)
        p.add_argument("--mono", required=True)
        p.add_argument("--snapshot", required=True)
        p.add_argument("--max-phrase-len", type=int, default=5)
        p.add_argument("--max-length-ratio", type=float, default=3.0)
        p.add_argument("--min-alignment-coverage", type=float, default=0.5)
        p.add_argument("--order", type=int, default=3, help="n-gram 语言模型阶数")

    train_p = sub.add_parser("train", help="短语表诱导 + 语言模型训练并写快照")
    add_common(train_p)
    train_p.set_defaults(func=cmd_train)

    update_p = sub.add_parser("update", help="语料增补后的增量快照更新")
    add_common(update_p)
    update_p.set_defaults(func=cmd_update)

    def add_decode_args(p: argparse.ArgumentParser) -> None:
        add_common(p)
        p.add_argument("--test", required=True)
        p.add_argument("--output", required=True)
        p.add_argument("--beam-size", type=int, default=5)
        p.add_argument("--nbest", type=int, default=3)
        p.add_argument("--weight-tm", type=float, default=1.0)
        p.add_argument("--weight-lm", type=float, default=1.0)
        p.add_argument("--phrase-penalty", type=float, default=0.5)
        p.add_argument("--word-penalty", type=float, default=0.1)
        p.add_argument("--oov-penalty", type=float, default=-10.0)
        p.add_argument("--seed", type=int, default=42, help="复现标注（系统无随机源）")

    decode_p = sub.add_parser("decode", help="柱搜索解码并输出 n-best 报告")
    add_decode_args(decode_p)
    decode_p.set_defaults(func=cmd_decode)

    check_p = sub.add_parser("crosscheck", help="与独立穷举参考解码器比对 n-best")
    add_decode_args(check_p)
    check_p.set_defaults(func=cmd_crosscheck)

    pipe_p = sub.add_parser("pipeline", help="一次完成训练、解码与交叉比对")
    add_decode_args(pipe_p)
    pipe_p.set_defaults(func=cmd_pipeline)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    errors = ErrorCollector()
    rc = args.func(args, errors)
    _print_errors(errors)
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
