"""命令行入口：analyze / confirm / summary / reviews。"""
from __future__ import annotations

import argparse
import json
import sys
import wave

import numpy as np

from .pipeline import E_NOSIGNAL, E_OK, analyze, load_config
from .store import Store, file_sha1

EXIT_NOSIGNAL = 3


def read_wav_mono(path):
    """读取单声道 16bit PCM WAV，返回 (float64[-1,1], 采样率)。"""
    with wave.open(path, "rb") as wf:
        if wf.getnchannels() != 1:
            raise ValueError("仅支持单声道录音")
        if wf.getsampwidth() != 2:
            raise ValueError("仅支持 16bit PCM")
        sr = wf.getframerate()
        raw = wf.readframes(wf.getnframes())
    data = np.frombuffer(raw, dtype="<i2").astype(np.float64) / 32768.0
    return data, sr


def _print_progression(segments):
    print("和弦进程:")
    print(f"  {'起始(s)':>8} {'结束(s)':>8} {'时长(s)':>7}  {'标签':<8}"
          f" {'置信度':>6}  状态")
    for s in segments:
        dur = s["end_sec"] - s["start_sec"]
        print(f"  {s['start_sec']:8.3f} {s['end_sec']:8.3f} {dur:7.3f}"
              f"  {s['label']:<8} {s['confidence']:6.3f}  {s['status']}")


def _print_reviews(reviews):
    if not reviews:
        print("复核清单: 无低置信度区间")
        return
    print("复核清单（待人工复核）:")
    for r in reviews:
        alts = "/".join(a["label"] for a in r["alternatives"]) or "-"
        print(f"  [{r['start_sec']:8.3f}, {r['end_sec']:8.3f}] 标签={r['label']}"
              f" 置信度={r['confidence']:.3f} 依据={r['reason']} 候选替代={alts}")


def cmd_analyze(args):
    config = load_config(args.config)
    db_path = args.db or config.get("database_path", "archive.db")
    samples, sr = read_wav_mono(args.wav)
    start = int(args.start_sec * sr) if args.start_sec is not None else 0
    end = int(args.end_sec * sr) if args.end_sec is not None else len(samples)
    start = max(0, min(start, len(samples)))
    end = max(start, min(end, len(samples)))
    region = samples[start:end]

    store = Store(db_path)
    try:
        rec_id = store.upsert_recording(args.wav, file_sha1(args.wav), sr, len(samples))
        cfg_id = store.upsert_config(config)
        confirmed = store.confirmed_entries(rec_id, cfg_id)

        result = analyze(region, sr, config, region_offset=start,
                         confirmed=confirmed)

        run_id = store.create_run(rec_id, cfg_id, result["code"],
                                  rms=result["energy"]["rms"],
                                  peak=result["energy"]["peak"])

        if args.annotations:
            with open(args.annotations, "r", encoding="utf-8") as fh:
                store.save_annotations(run_id, json.load(fh))

        if result["code"] == E_NOSIGNAL:
            print(f"业务码: {E_NOSIGNAL} ({result['reason']})")
            print(f"实测能量: rms={result['energy']['rms']:.8f}"
                  f" peak={result['energy']['peak']:.8f}")
            print("未输出和弦进程。")
            return EXIT_NOSIGNAL

        store.save_frames(run_id, result["frame_metas"], result["frame_energies"])
        store.save_segments(run_id, result["segments"])
        store.save_reviews(run_id, result["reviews"])

        if args.dump_dir:
            import os
            os.makedirs(args.dump_dir, exist_ok=True)
            np.savez_compressed(
                os.path.join(args.dump_dir, "frames.npz"),
                spectra=result["spectra"],
                saliences=result["saliences"],
                harmonic_matches=result["harmonic_matches"],
                cqt_freqs=result["cqt_freqs"])

        print(f"业务码: {E_OK}")
        print(f"处理时长: {result['summary']['processed_duration_sec']:.3f}s,"
              f" 帧数: {len(result['frame_metas'])},"
              f" 音符事件: {len(result['note_events'])}"
              f" (弱声部 {sum(1 for e in result['note_events'] if e['weak'])})")
        _print_progression(result["segments"])
        _print_reviews(result["reviews"])
        summary = result["summary"]
        print(f"复核摘要: 低置信区间 {summary['n_review']} 个,"
              f" 依据分类 {json.dumps(summary['review_reason_counts'], ensure_ascii=False)}")
        return 0
    finally:
        store.close()


def cmd_confirm(args):
    config = load_config(args.config)
    db_path = args.db or config.get("database_path", "archive.db")
    store = Store(db_path)
    try:
        rec_id = store.recording_by_path_or_id(args.recording)
        cfg_id = store.upsert_config(config)
        store.add_confirmed(rec_id, cfg_id, args.start_sec, args.end_sec, args.label)
        print(f"已确认: recording={rec_id} [{args.start_sec}, {args.end_sec}]"
              f" -> {args.label}（重新 analyze 后生效并移出复核清单）")
        return 0
    finally:
        store.close()


def _load_run(store, args):
    config = load_config(args.config)
    rec_id = store.recording_by_path_or_id(args.recording)
    cfg_id = store.upsert_config(config)
    row = store.latest_run(rec_id, cfg_id)
    if row is None:
        raise SystemExit("该录音在此配置下尚无分析结果，请先运行 analyze")
    return row[0]


def cmd_summary(args):
    store = Store(args.db)
    try:
        run_id = _load_run(store, args)
        segments = store.fetch_segments(run_id)
        reviews = store.fetch_reviews(run_id)
        total = segments[-1][2] - segments[0][1] if segments else 0.0
        print(f"复核摘要 (run={run_id}): 待处理时长 {total:.3f}s")
        for _idx, s0, s1, label, conf, status, _alts in segments:
            print(f"  [{s0:8.3f}, {s1:8.3f}] {label:<8} 置信度={conf:.3f} {status}")
        reason_counts = {}
        for _s0, _s1, _label, _conf, reason, _alts in reviews:
            primary = reason.split(",")[0]
            reason_counts[primary] = reason_counts.get(primary, 0) + 1
        print(f"低置信区间数量: {len(reviews)},"
              f" 依据分类: {json.dumps(reason_counts, ensure_ascii=False)}")
        return 0
    finally:
        store.close()


def cmd_reviews(args):
    store = Store(args.db)
    try:
        run_id = _load_run(store, args)
        reviews = store.fetch_reviews(run_id)
        if not reviews:
            print("复核清单为空")
            return 0
        for s0, s1, label, conf, reason, alts in reviews:
            alt_labels = "/".join(a["label"] for a in json.loads(alts)) or "-"
            print(f"[{s0:8.3f}, {s1:8.3f}] 标签={label} 置信度={conf:.3f}"
                  f" 依据={reason} 候选替代={alt_labels}")
        return 0
    finally:
        store.close()


def build_parser():
    parser = argparse.ArgumentParser(
        prog="chord_tool", description="园林声景和弦进程离线分析工具")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("analyze", help="分析录音并输出和弦进程与复核摘要")
    p.add_argument("--wav", required=True)
    p.add_argument("--config", default="config.json")
    p.add_argument("--db", default=None)
    p.add_argument("--start-sec", type=float, default=None)
    p.add_argument("--end-sec", type=float, default=None)
    p.add_argument("--annotations", default=None, help="人工标注重点时段 JSON")
    p.add_argument("--dump-dir", default=None, help="导出逐帧谱/显著性 npz")
    p.set_defaults(func=cmd_analyze)

    p = sub.add_parser("confirm", help="人工确认某区间和弦标签")
    p.add_argument("--recording", required=True, help="录音路径或 id")
    p.add_argument("--config", default="config.json")
    p.add_argument("--db", default=None)
    p.add_argument("--start-sec", type=float, required=True)
    p.add_argument("--end-sec", type=float, required=True)
    p.add_argument("--label", required=True)
    p.set_defaults(func=cmd_confirm)

    for name, func, help_text in (
            ("summary", cmd_summary, "输出复核摘要"),
            ("reviews", cmd_reviews, "输出复核清单")):
        p = sub.add_parser(name, help=help_text)
        p.add_argument("--recording", required=True)
        p.add_argument("--config", default="config.json")
        p.add_argument("--db", default="archive.db")
        p.set_defaults(func=func)

    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
