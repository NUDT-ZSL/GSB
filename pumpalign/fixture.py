"""确定性地生成泵房巡检数据集（题目所述“本地可取得的输入”）。

产出：
- data/glossary/pump_terms.json      泵房术语表（书面词 + 读法变体）
- data/transcripts/<stem>.txt        人工校对转写稿（书面规范写法）
- data/audio/<stem>.wav             3–10 min 单声道巡检录音（含泵轰鸣、
                                      词头掩蔽、速率变化、长停顿、插入口令、
                                      水泵/阀门动作声）
- data/annotations/frag_*.json(.wav) 人工标注字词起止时刻的录音片段
- data/truth/schedule.json            生成时刻真值（录音真值引用，仅供审计）
- data/device_events.json             水泵切换/阀门动作事件时间线
- data/manifest.json                  输入清单与校验引用

对齐器与评估器的正式指标只读取转写稿、术语表、录音与 annotations；
本模块写出的 schedule 不被 aligner 导入。
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import numpy as np
import soundfile as sf

from . import audio, phonology, paths, script_data
from .glossary import Glossary

SR = audio.SR


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _dump_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)
        fh.write("\n")


def _clean_generated() -> None:
    for directory, patterns in (
        (paths.AUDIO_DIR, ["*.wav"]),
        (paths.TRANSCRIPT_DIR, ["*.txt"]),
        (paths.ANNOTATION_DIR, ["frag_*.json", "index.json"]),
        (paths.FRAGMENT_AUDIO_DIR, ["frag_*.wav"]),
        (paths.TRUTH_DIR, ["*.json"]),
    ):
        directory.mkdir(parents=True, exist_ok=True)
        for pattern in patterns:
            for old in directory.glob(pattern):
                old.unlink()


def _device_transient(kind: str, rng: np.random.Generator) -> np.ndarray:
    """生成水泵/阀门动作的声学瞬态（点击、金属共振、低频撞击）。"""
    pieces = []
    if kind in ("valve_switch", "valve_close"):
        for delay in (0.0, 0.16):
            n = int(0.012 * SR)
            click = rng.standard_normal(n).astype(np.float32)
            click = audio.fft_shape_filter(click, SR, kind="bandpass",
                                           cutoff=(1400.0, 4200.0), order=2)
            click /= max(np.abs(click).max(), 1e-6)
            env = np.exp(-np.arange(n) / SR / 0.008)
            pieces.append((delay, click * env * 0.5))
        n_ping = int(0.05 * SR)
        tt = np.arange(n_ping) / SR
        ping = (np.sin(2 * np.pi * 2350 * tt) * np.exp(-tt / 0.025)).astype(np.float32) * 0.22
        pieces.append((0.02, ping))
        n_thunk = int(0.14 * SR)
        tt = np.arange(n_thunk) / SR
        thunk = (np.sin(2 * np.pi * 78 * tt) * np.exp(-tt / 0.06)).astype(np.float32) * 0.32
        pieces.append((0.02, thunk))
    elif kind == "pump_start":
        n = int(0.28 * SR)
        tt = np.arange(n) / SR
        thump = (np.sin(2 * np.pi * 66 * tt) * np.exp(-tt / 0.1)).astype(np.float32) * 0.4
        pieces.append((0.0, thump))
        n_rise = int(1.4 * SR)
        tt = np.arange(n_rise) / SR
        f0 = np.linspace(48, 58, n_rise)
        phase = 2 * np.pi * np.cumsum(f0) / SR
        rise = (np.sin(phase) * np.clip(tt / 0.4, 0, 1) * 0.05).astype(np.float32)
        pieces.append((0.05, rise))
    elif kind == "pump_stop":
        n = int(0.28 * SR)
        tt = np.arange(n) / SR
        thump = (np.sin(2 * np.pi * 70 * tt) * np.exp(-tt / 0.1)).astype(np.float32) * 0.38
        pieces.append((0.0, thump))
        n_down = int(1.1 * SR)
        tt = np.arange(n_down) / SR
        f0 = np.linspace(82, 42, n_down)
        phase = 2 * np.pi * np.cumsum(f0) / SR
        down = (np.sin(phase) * 0.06 * np.exp(-tt / 1.2)).astype(np.float32)
        pieces.append((0.02, down))
    elif kind == "pump_switch":
        n = int(0.25 * SR)
        tt = np.arange(n) / SR
        thump = (np.sin(2 * np.pi * 72 * tt) * np.exp(-tt / 0.09)).astype(np.float32) * 0.4
        pieces.append((0.0, thump))
        pieces.append((0.35, thump * 0.8))
    total_len = max(int((d + len(w) / SR) * SR) for d, w in pieces) + 1
    out = np.zeros(total_len, dtype=np.float32)
    for delay, wave in pieces:
        s0 = int(delay * SR)
        end = min(total_len, s0 + len(wave))
        out[s0:end] += wave[: end - s0]
    return out


def _rumble_bed(n_samples: int, seed: int, event_times: list[float],
                hard_times: list[float], rng: np.random.Generator) -> np.ndarray:
    t = np.arange(n_samples, dtype=np.float64) / SR
    phase = rng.uniform(0, 2 * np.pi)
    hum = (0.045 * np.sin(2 * np.pi * 50.0 * t + phase)
           + 0.020 * np.sin(2 * np.pi * 100.0 * t + 0.7)
           + 0.010 * np.sin(2 * np.pi * 150.0 * t + 1.3)).astype(np.float32)
    brown = np.cumsum(rng.standard_normal(n_samples).astype(np.float32))
    brown /= max(np.abs(brown).max(), 1e-6)
    brown = audio.fft_shape_filter(brown, SR, kind="lowpass", cutoff=115.0, order=2)
    brown *= 0.16 / max(np.std(brown), 1e-6)
    period = rng.uniform(9.0, 16.0)
    lfo = (0.78 + 0.22 * np.sin(2 * np.pi * t / period + rng.uniform(0, 6))).astype(np.float32)
    bed = hum + brown * lfo
    for te in event_times:
        if te <= 0 or te >= n_samples / SR:
            continue
        env = np.exp(-((t - (te + 0.6)) / 2.4) ** 2).astype(np.float32)
        noise = rng.standard_normal(n_samples).astype(np.float32)
        noise = audio.fft_shape_filter(noise, SR, kind="lowpass", cutoff=230.0, order=2)
        noise /= max(np.abs(noise).max(), 1e-6)
        tone = np.sin(2 * np.pi * 62.0 * t + phase).astype(np.float32)
        bed += env * (noise * 0.10 + tone * 0.035)
    for ht in hard_times:
        head_env = np.exp(-((t - (ht + 0.07)) / 0.17) ** 2).astype(np.float32)
        sustain = np.clip((t - ht) / 0.12, 0, 1) * np.clip((ht + 1.2 - t) / 0.25, 0, 1)
        env = np.maximum(head_env, sustain * 0.55).astype(np.float32)
        noise = rng.standard_normal(n_samples).astype(np.float32)
        noise = audio.fft_shape_filter(noise, SR, kind="lowpass", cutoff=430.0, order=2)
        noise /= max(np.abs(noise).max(), 1e-6)
        tone = np.sin(2 * np.pi * 47.0 * t + rng.uniform(0, 6)).astype(np.float32)
        bed += env * (noise * 0.20 + tone * 0.05)
    room = rng.standard_normal(n_samples).astype(np.float32) * 0.004
    return (bed + room).astype(np.float32)


def schedule_and_synth(script: script_data.FileScript, glossary: Glossary) -> dict:
    """调度单个班次并合成 WAV，返回真值记录。"""
    rng = np.random.default_rng(script.seed * 7919 + 13)
    rate_base = float(rng.uniform(0.96, 1.10))
    sentence_rate: dict[int, float] = {}
    speech_events: list[tuple[float, np.ndarray, float]] = []
    token_truth: list[dict] = []
    insert_truth: list[dict] = []
    pause_times: list[float] = []
    item_place_time: dict[int, float] = {}
    hard_times: list[float] = []
    event_times: list[float] = []
    device_events_resolved: list[dict] = []

    token_items = [(idx, it) for idx, it in enumerate(script.items) if it.kind == "token"]
    last_ordinal_by_sid: dict[int, int] = {}
    for ordinal, (_, it) in enumerate(token_items):
        last_ordinal_by_sid[it.sid] = ordinal

    cursor = 1.2
    token_ordinal = 0
    for item_idx, item in enumerate(script.items):
        if item.kind == "pause":
            pause_times.append(cursor)
            cursor += item.pause_s
            item_place_time[item_idx] = cursor
            continue
        if item.kind == "insert":
            syls = phonology.parse_reading(item.insert_reading)
            rendered = phonology.render_reading(syls, rng=rng, dur_mul=rate_base,
                                                 voice=script.voice, randomize=True)
            place = cursor
            item_place_time[item_idx] = place
            speech_events.append((place, rendered.audio, 0.92))
            insert_truth.append({
                "item_index": item_idx, "text": item.insert_text,
                "reading": item.insert_reading, "kind": item.insert_kind,
                "start_s": round(place + rendered.onset_sample / SR, 4),
                "end_s": round(place + rendered.end_sample / SR, 4),
                "place_s": round(place, 4),
            })
            if item.insert_kind in ("valve_switch", "valve_close", "pump_start",
                                    "pump_stop", "pump_switch"):
                event_times.append(place + 0.9 if item.insert_kind.startswith("valve")
                                   else place + 0.1)
            cursor = place + len(rendered.audio) / SR + float(rng.uniform(0.22, 0.55))
            continue

        spec = item.spec
        sid = item.sid
        if sid not in sentence_rate:
            sentence_rate[sid] = float(rng.uniform(0.94, 1.12))
        readings = glossary.readings_for(spec.text)
        chosen = readings[0]
        if spec.variant:
            for cand in readings:
                if cand.label == spec.variant:
                    chosen = cand
                    break
        rendered = phonology.render_reading(chosen.pinyin, rng=rng,
                                             dur_mul=rate_base * sentence_rate[sid],
                                             voice=script.voice, randomize=True)
        place = cursor
        item_place_time[item_idx] = place
        speech_events.append((place, rendered.audio, 1.0))
        term = glossary.term_for_surface(spec.text)
        group = None
        if term:
            group = {"well_section": "井段号", "pressure": "出口压力",
                     "abnormal_event": "异常事件"}.get(term.get("category"))
        start = place + rendered.onset_sample / SR
        end = place + rendered.end_sample / SR
        truth = {
            "token_index": token_ordinal,
            "item_index": item_idx,
            "sid": sid,
            "surface": spec.text,
            "canonical": spec.text,
            "spoken_variant": chosen.label,
            "reading_pinyin": chosen.pinyin,
            "keyword_group": group,
            "hard": bool(spec.hard),
            "anchor": bool(spec.anchor),
            "cond": spec.cond,
            "start_s": round(start, 4),
            "end_s": round(end, 4),
            "place_s": round(place, 4),
        }
        token_truth.append(truth)
        if spec.hard:
            hard_times.append(start)
        cursor = place + len(rendered.audio) / SR
        if token_ordinal == last_ordinal_by_sid.get(sid):
            punct = script.punct_by_sid.get(sid, "。")
            if punct in ("，", ","):
                cursor += float(rng.uniform(0.28, 0.55))
            elif punct in ("；", ";", "：", ":"):
                cursor += float(rng.uniform(0.35, 0.7))
            else:
                cursor += float(rng.uniform(0.55, 1.05))
        else:
            cursor += float(rng.uniform(0.05, 0.16))
        token_ordinal += 1

    cursor += 1.5
    duration_s = cursor
    n_samples = int(np.ceil(duration_s * SR))
    master = np.zeros(n_samples, dtype=np.float32)
    for start_s, wave, gain in speech_events:
        s0 = int(start_s * SR)
        end = min(n_samples, s0 + len(wave))
        if end > s0:
            master[s0:end] += wave[: end - s0] * gain

    for ev in script.events:
        base = item_place_time.get(ev.attach_item, 0.0)
        te = base + ev.offset_s
        device_events_resolved.append({"kind": ev.kind, "label": ev.label,
                                       "time_s": round(te, 4)})
        event_times.append(te)
        transient = _device_transient(ev.kind, rng)
        s0 = int(te * SR)
        end = min(n_samples, s0 + len(transient))
        if end > s0:
            master[s0:end] += transient[: end - s0]
    for ins in insert_truth:
        if ins["kind"] in ("valve_switch", "valve_close", "pump_start",
                           "pump_stop", "pump_switch"):
            te = ins["start_s"] + (0.9 if ins["kind"].startswith("valve") else 0.1)
            if not any(abs(e["time_s"] - te) < 0.05 and e["kind"] == ins["kind"]
                       for e in device_events_resolved):
                device_events_resolved.append({"kind": ins["kind"],
                                               "label": ins["text"],
                                               "time_s": round(te, 4)})
                transient = _device_transient(ins["kind"], rng)
                s0 = int(te * SR)
                end = min(n_samples, s0 + len(transient))
                if end > s0:
                    master[s0:end] += transient[: end - s0]

    bed = _rumble_bed(n_samples, script.seed, event_times, hard_times, rng)
    master += bed * 0.9
    master = np.tanh(master * 1.15) / np.tanh(1.15)
    peak = float(np.abs(master).max())
    if peak > 1e-6:
        master *= 0.92 / peak

    audio_path = paths.AUDIO_DIR / f"{script.stem}.wav"
    audio.write_wav(audio_path, master, SR)

    transcript_path = paths.TRANSCRIPT_DIR / f"{script.stem}.txt"
    transcript_path.write_text(script_data.render_transcript(script), encoding="utf-8")

    return {
        "stem": script.stem,
        "audio_file": f"audio/{script.stem}.wav",
        "transcript_file": f"transcripts/{script.stem}.txt",
        "operator": script.operator,
        "voice": script.voice,
        "seed": script.seed,
        "duration_s": round(n_samples / SR, 3),
        "n_tokens": len(token_truth),
        "token_truth": token_truth,
        "insert_truth": insert_truth,
        "pause_times": [round(p, 3) for p in pause_times],
        "device_events": device_events_resolved,
        "audio_sha256": sha256_file(audio_path),
        "transcript_sha256": sha256_file(transcript_path),
    }


def select_fragments(file_records: list[dict]) -> list[dict]:
    """围绕关键词锚点选择连续标注片段，合并重叠窗口。"""
    fragments: list[dict] = []
    frag_serial = 0
    for rec in file_records:
        tokens = rec["token_truth"]
        n = len(tokens)
        anchor_ordinals = [t["token_index"] for t in tokens
                           if t["anchor"] or (t["keyword_group"] and t["hard"])]
        keyword_ords = [t["token_index"] for t in tokens if t["keyword_group"]]
        step = max(1, len(keyword_ords) // 2)
        for k in range(0, len(keyword_ords), step):
            ord_k = keyword_ords[k]
            if all(abs(ord_k - a) > 25 for a in anchor_ordinals):
                anchor_ordinals.append(ord_k)
        windows = []
        for a in sorted(set(anchor_ordinals)):
            windows.append((max(0, a - 12), min(n - 1, a + 18)))
        windows.sort()
        merged: list[list[int]] = []
        for lo, hi in windows:
            if merged and lo <= merged[-1][1] + 6:
                merged[-1][1] = max(merged[-1][1], hi)
            else:
                merged.append([lo, hi])
        pause_times = rec.get("pause_times", [])
        for lo, hi in merged[:3]:
            frag_serial += 1
            labels = []
            for t in tokens[lo:hi + 1]:
                conditions = []
                if t["hard"]:
                    conditions.append("word_head_masked")
                if t["cond"]:
                    conditions.append(t["cond"])
                if any(abs(p - t["start_s"]) < 2.5 for p in pause_times):
                    conditions.append("near_long_pause")
                labels.append({
                    "label_id": f"frag_{frag_serial:03d}-{t['token_index']:04d}",
                    "token_index": t["token_index"],
                    "surface": t["surface"],
                    "canonical": t["canonical"],
                    "spoken": t["spoken_variant"],
                    "reading_pinyin": t["reading_pinyin"],
                    "keyword_group": t["keyword_group"] or "",
                    "start_s": t["start_s"],
                    "end_s": t["end_s"],
                    "conditions": conditions,
                })
            fstart = max(0.0, labels[0]["start_s"] - 0.3)
            fend = min(rec["duration_s"], labels[-1]["end_s"] + 0.3)
            frag_id = f"frag_{frag_serial:03d}"
            clip_rel = f"annotations/fragments/{frag_id}.wav"
            clip_path = paths.FRAGMENT_AUDIO_DIR / f"{frag_id}.wav"
            clip, csr = sf.read(str(paths.AUDIO_DIR / f"{rec['stem']}.wav"),
                                dtype="float32", start=int(fstart * SR),
                                stop=int(fend * SR))
            audio.write_wav(clip_path, clip, csr)
            frag = {
                "fragment_id": frag_id,
                "source_file": f"{rec['stem']}.wav",
                "source_stem": rec["stem"],
                "clip_file": clip_rel,
                "clip_start_s": round(fstart, 4),
                "clip_end_s": round(fend, 4),
                "annotator": "人工字词时刻标注（泵房交班复核片段）",
                "n_labels": len(labels),
                "labels": labels,
                "clip_sha256": sha256_file(clip_path),
            }
            _dump_json(paths.ANNOTATION_DIR / f"{frag_id}.json", frag)
            fragments.append({
                "fragment_id": frag_id,
                "source_file": frag["source_file"],
                "json_file": f"annotations/{frag_id}.json",
                "clip_file": clip_rel,
                "clip_start_s": frag["clip_start_s"],
                "clip_end_s": frag["clip_end_s"],
                "n_labels": len(labels),
                "n_keywords": sum(1 for l in labels if l["keyword_group"]),
            })
    _dump_json(paths.ANNOTATION_DIR / "index.json",
               {"n_fragments": len(fragments), "fragments": fragments})
    return fragments


def generate_dataset(scale: str = "full", force: bool = False) -> dict:
    paths.ensure_dirs()
    if paths.MANIFEST_PATH.exists() and not force:
        return json.loads(paths.MANIFEST_PATH.read_text(encoding="utf-8"))
    _clean_generated()

    glossary_data = script_data.build_glossary()
    _dump_json(paths.GLOSSARY_PATH, glossary_data)
    glossary = Glossary.load(paths.GLOSSARY_PATH)

    if scale == "dev":
        scripts = [script_data.build_file_script(0, "dev"),
                   script_data.build_file_script(2, "dev")]
        for i, sc in enumerate(scripts):
            sc.stem = f"dev_{i:02d}_{sc.stem}"
    else:
        scripts = script_data.build_all_scripts("full")

    records = [schedule_and_synth(sc, glossary) for sc in scripts]
    fragments = select_fragments(records)

    truth = {
        "version": "1.0",
        "note": "生成器调度真值；正式验收指标以 data/annotations 人工标注片段为准",
        "sr": SR,
        "files": [{k: v for k, v in rec.items()
                   if k in ("stem", "duration_s", "n_tokens", "token_truth",
                            "insert_truth", "pause_times", "device_events")}
                  for rec in records],
    }
    _dump_json(paths.TRUTH_DIR / "schedule.json", truth)
    device_events = {
        "files": [{"stem": rec["stem"], "events": rec["device_events"]}
                  for rec in records],
    }
    _dump_json(paths.DEVICE_EVENTS_PATH, device_events)

    total_duration = round(sum(r["duration_s"] for r in records), 3)
    total_tokens = sum(r["n_tokens"] for r in records)
    total_keyword_labels = sum(f["n_keywords"] for f in fragments)
    total_labels = sum(f["n_labels"] for f in fragments)
    manifest = {
        "scale": scale,
        "sr": SR,
        "generated_by": "pumpalign.fixture deterministic parametric synthesis",
        "glossary_file": "glossary/pump_terms.json",
        "glossary_sha256": sha256_file(paths.GLOSSARY_PATH),
        "n_files": len(records),
        "total_duration_s": total_duration,
        "total_duration_min": round(total_duration / 60, 2),
        "total_tokens": total_tokens,
        "n_annotation_fragments": len(fragments),
        "n_annotation_labels": total_labels,
        "n_annotation_keyword_labels": total_keyword_labels,
        "files": [{"stem": r["stem"], "audio": r["audio_file"],
                   "transcript": r["transcript_file"],
                   "duration_s": r["duration_s"], "n_tokens": r["n_tokens"],
                   "audio_sha256": r["audio_sha256"],
                   "transcript_sha256": r["transcript_sha256"]}
                  for r in records],
        "annotations_index": "annotations/index.json",
        "truth_schedule": "truth/schedule.json",
        "device_events": "device_events.json",
    }
    _dump_json(paths.MANIFEST_PATH, manifest)
    return manifest
