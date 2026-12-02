"""内核命令行入口。

用法:
  python -m stretch_kernel generate --work-dir artifacts/run
  python -m stretch_kernel run      --work-dir artifacts/run
  python -m stretch_kernel check-align --work-dir artifacts/run
  python -m stretch_kernel verify   --work-dir artifacts/run
  python -m stretch_kernel serve    --work-dir artifacts/run --port 8765
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

import numpy as np
import soundfile as sf

from .alignment import make_bad_annotation_example, problem_summary, validate_annotations
from .config import E_ALIGN, OK, StretchConfig
from .generator import generate_clip, default_segments
from .pipeline import SegmentRequest, process_segment
from .server import serve
from .store import ResultStore


def _write_json(path: Path, payload: dict) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True),
                    encoding="utf-8")


def cmd_generate(args, cfg: StretchConfig) -> int:
    work = Path(args.work_dir)
    work.mkdir(parents=True, exist_ok=True)
    clip = generate_clip(seed=args.seed, sample_rate=cfg.sample_rate)
    sf.write(str(work / "source.wav"), clip.pcm, clip.sample_rate, subtype="PCM_16")
    np.save(work / "f0_track.npy", clip.f0_track)
    _write_json(work / "words.truth.json", {
        "sample_rate": clip.sample_rate,
        "rng_seed": clip.rng_seed,
        "words": [w.to_dict() for w in clip.words],
    })
    _write_json(work / "segments.json",
                {"segments": default_segments(clip)})
    print(f"[generate] {len(clip.pcm)} samples @ {clip.sample_rate}Hz, "
          f"{len(clip.words)} words -> {work}")
    return 0


def _build_state_inputs(work: Path, cfg: StretchConfig, seed: int):
    clip = generate_clip(seed=seed, sample_rate=cfg.sample_rate)
    specs = {s["seg_id"]: s for s in default_segments(clip)}
    store = ResultStore(work / "stretch.db", work / "audio")
    return clip, specs, store


def cmd_run(args, cfg: StretchConfig) -> int:
    work = Path(args.work_dir)
    work.mkdir(parents=True, exist_ok=True)
    clip, specs, store = _build_state_inputs(work, cfg, args.seed)
    words = [w.to_dict() for w in clip.words]
    summary = []
    for seg_id in sorted(specs):
        spec = specs[seg_id]
        req = SegmentRequest(
            seg_id, spec["start"], spec["end"],
            float(spec["target_duration_s"]), spec.get("word_targets"),
        )
        outcome = process_segment(clip.pcm, clip.sample_rate, words, req, cfg)
        if outcome.get("code") not in (OK, None):
            summary.append({"seg_id": seg_id, "code": outcome["code"]})
            continue
        report, out_pcm = outcome["report"], outcome["output_pcm"]
        request_hash = hashlib.sha256(
            json.dumps(spec, ensure_ascii=False, sort_keys=True).encode()
        ).hexdigest()
        saved = store.save_run(seg_id, spec, request_hash, report, out_pcm, clip.sample_rate)
        _write_json(work / f"{seg_id}.report.json", report)
        summary.append({
            "seg_id": seg_id,
            "version": saved["version"],
            "requested_ratio": report["requested_ratio"],
            "applied_ratio": report["applied_segment_ratio"],
            "limit_hit": report["segment_limit_hit"],
            "over_limit_words": len(report["over_limit_words"]),
            "pitch_failures": len(report["pitch_failures"]),
            "alignment_failures": len(report["alignment_failures"]),
            "output_sha256": report["output_sha256"],
        })
    store.close()
    _write_json(work / "run_summary.json", {"segments": summary})
    print(f"[run] {len(summary)} segments processed -> {work}")
    for row in summary:
        print("  " + json.dumps(row, ensure_ascii=False, sort_keys=True))
    return 0


def cmd_check_align(args, cfg: StretchConfig) -> int:
    work = Path(args.work_dir)
    clip = generate_clip(seed=args.seed, sample_rate=cfg.sample_rate)
    bad = make_bad_annotation_example(clip.words, clip.pcm.size)
    result = validate_annotations(clip.pcm, clip.sample_rate, bad)
    payload = {"code": result["code"], "problems": result["problems"],
               "summary": problem_summary(result["problems"])}
    _write_json(work / "e_align_demo.json", payload)
    print(f"[check-align] code={result['code']} (期望 E_ALIGN={E_ALIGN})")
    print("  " + payload["summary"])
    return 0 if result["code"] == E_ALIGN else 1


def cmd_verify(args, cfg: StretchConfig) -> int:
    """端到端验收: 确定性、音高、对齐、超限、E_ALIGN、持久化。"""
    work = Path(args.work_dir)
    work.mkdir(parents=True, exist_ok=True)
    checks = []

    # 1. 生成器确定性
    a = generate_clip(seed=args.seed, sample_rate=cfg.sample_rate)
    b = generate_clip(seed=args.seed, sample_rate=cfg.sample_rate)
    checks.append({
        "name": "generator_deterministic",
        "passed": bool(np.array_equal(a.pcm, b.pcm)
                       and all(x.start == y.start and x.end == y.end
                               for x, y in zip(a.words, b.words))),
    })

    words = [w.to_dict() for w in a.words]
    specs = {s["seg_id"]: s for s in default_segments(a)}

    # 2. 每段处理两遍, PCM 与重映射逐项一致 + 音高/对齐容差 + 超限标记
    store = ResultStore(work / "verify.db", work / "verify_audio")
    for seg_id, spec in sorted(specs.items()):
        req = SegmentRequest(seg_id, spec["start"], spec["end"],
                             float(spec["target_duration_s"]), spec.get("word_targets"))
        r1 = process_segment(a.pcm, a.sample_rate, words, req, cfg)
        r2 = process_segment(a.pcm, a.sample_rate, words, req, cfg)
        rep1, rep2 = r1["report"], r2["report"]
        same_pcm = bool(np.array_equal(r1["output_pcm"], r2["output_pcm"]))
        same_map = all(
            w1["mapped_start"] == w2["mapped_start"] and
            w1["mapped_end"] == w2["mapped_end"]
            for w1, w2 in zip(rep1["words"], rep2["words"])
        )
        pitch_ok = all(w["pitch"]["in_tolerance"] for w in rep1["words"])
        align_ok = all(w["alignment_in_tolerance"] for w in rep1["words"])
        # 独立依据: 内嵌 f0_track 在伸缩后浊音词上仍应匹配
        indep_pitch = _independent_pitch_check(a, r1, cfg)
        checks.append({"name": f"{seg_id}:rerun_pcm_identical", "passed": same_pcm})
        checks.append({"name": f"{seg_id}:rerun_remap_identical", "passed": same_map})
        checks.append({"name": f"{seg_id}:pitch_kept", "passed": pitch_ok})
        checks.append({"name": f"{seg_id}:alignment_in_tol", "passed": align_ok})
        checks.append({"name": f"{seg_id}:independent_f0_check", "passed": indep_pitch})

        request_hash = hashlib.sha256(
            json.dumps(spec, ensure_ascii=False, sort_keys=True).encode()
        ).hexdigest()
        reused = store.find_reusable(seg_id, request_hash)
        if reused is None:
            saved = store.save_run(seg_id, spec, request_hash, rep1,
                                   r1["output_pcm"], a.sample_rate)
            saved_version = saved["version"]
        else:
            saved_version = reused["version"]
        checks.append({
            "name": f"{seg_id}:store_reuse",
            "passed": store.find_reusable(seg_id, request_hash) is not None
                      and store.find_reusable(seg_id, request_hash)["version"] == saved_version,
        })

    # 3. 超限段与超限词确实被标记
    s4 = process_segment(
        a.pcm, a.sample_rate, words,
        SegmentRequest("S4", specs["S4"]["start"], specs["S4"]["end"],
                       float(specs["S4"]["target_duration_s"])), cfg)["report"]
    checks.append({"name": "S4:segment_over_limit_flagged",
                   "passed": s4["segment_limit_hit"] is True
                             and s4["applied_segment_ratio"] == cfg.max_stretch_ratio})
    s3 = process_segment(
        a.pcm, a.sample_rate, words,
        SegmentRequest("S3", specs["S3"]["start"], specs["S3"]["end"],
                       float(specs["S3"]["target_duration_s"]),
                       specs["S3"].get("word_targets")), cfg)["report"]
    checks.append({
        "name": "S3:word_over_limit_flagged",
        "passed": len(s3["over_limit_words"]) == 1
                  and s3["over_limit_words"][0]["text"] == "碹顶"
                  and s3["over_limit_words"][0]["applied_ratio"] == cfg.min_word_ratio,
    })
    # 超限清单按超出程度降序
    amounts = [r["exceed_amount"] for r in s3["over_limit_words"]]
    checks.append({"name": "S3:over_limit_sorted",
                   "passed": amounts == sorted(amounts, reverse=True)})

    # 4. E_ALIGN
    bad = make_bad_annotation_example(a.words, a.pcm.size)
    aligned = validate_annotations(a.pcm, a.sample_rate, bad)
    checks.append({"name": "bad_annotation_returns_E_ALIGN",
                   "passed": aligned["code"] == E_ALIGN and len(aligned["problems"]) >= 3})
    store.close()

    passed = sum(1 for c in checks if c["passed"])
    payload = {"total": len(checks), "passed": passed,
               "failed": len(checks) - passed, "checks": checks}
    _write_json(work / "verify_report.json", payload)
    for c in checks:
        print(f"  [{'PASS' if c['passed'] else 'FAIL'}] {c['name']}")
    print(f"[verify] {passed}/{len(checks)} passed")
    return 0 if passed == len(checks) else 1


def _independent_pitch_check(clip, outcome: dict, cfg: StretchConfig) -> bool:
    """以生成器内嵌 f0_track 为独立依据, 核对伸缩后浊音词基频。"""
    from .pitch import word_pitch_stats
    report = outcome["report"]
    seg_start = None
    for row in report["words"]:
        truth = clip.words[row["index"]]
        if truth.f0_mean <= 0:
            continue
        ref_med = float(np.median(clip.f0_track[truth.start:truth.end][
            clip.f0_track[truth.start:truth.end] > 0
        ]))
        out_stats = word_pitch_stats(
            outcome["output_pcm"], clip.sample_rate,
            row["mapped_start"], row["mapped_end"])
        if out_stats["median_f0"] <= 0:
            return False
        rel = abs(out_stats["median_f0"] - ref_med) / ref_med
        if rel > cfg.pitch_tol:
            return False
    return True


def cmd_serve(args, cfg: StretchConfig) -> int:
    serve(args.work_dir, host=args.host, port=args.port, cfg=cfg)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="stretch_kernel")
    sub = parser.add_subparsers(dest="cmd", required=True)
    def add_common(name):
        p = sub.add_parser(name)
        p.add_argument("--work-dir", default="artifacts/run")
        p.add_argument("--seed", type=int, default=20261203)
        return p

    add_common("generate")
    add_common("run")
    add_common("check-align")
    add_common("verify")
    p_serve = sub.add_parser("serve")
    p_serve.add_argument("--work-dir", default="artifacts/run")
    p_serve.add_argument("--seed", type=int, default=20261203)
    p_serve.add_argument("--host", default="127.0.0.1")
    p_serve.add_argument("--port", type=int, default=8765)
    args = parser.parse_args(argv)
    cfg = StretchConfig()
    return {
        "generate": cmd_generate,
        "run": cmd_run,
        "check-align": cmd_check_align,
        "verify": cmd_verify,
        "serve": cmd_serve,
    }[args.cmd](args, cfg)


if __name__ == "__main__":
    sys.exit(main())
