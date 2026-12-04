"""Fixed-seed multi-channel consultation recording constructor.

Given a declared configuration (sample rate, frame length/shift, channel set
and speaker list) this module synthesises the fixed batch of anonymous
consultation recordings.  Every recording carries:

* an embedded speaker/channel/text metadata chunk inside the WAV;
* a sidecar annotation with the speaker label, channel id and the exact
  per-phoneme start/end samples of the synthesis grid;
* a ``ground_truth_errors`` list describing the injected pronunciation bias
  (used only by the acceptance checks, never by the analyzer).

Re-running the constructor with the same configuration reproduces every output
byte-for-byte (no wall-clock or random global state is used).
"""

from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
from typing import Any

import numpy as np

from .channels import apply_channel
from .dictionary import REFERENCE_TEXT, SENTENCES, expand_text
from .phoneme_model import SpeakerParams, apply_speaker_coloration, render_phone
from .wavio import write_wav

BATCH_DIRS = ("audio", "annotations")


def _speaker_params(spec: dict[str, Any]) -> SpeakerParams:
    return SpeakerParams(
        id=spec["id"], name=spec.get("name", spec["id"]),
        f0_hz=float(spec["f0_hz"]), vtl=float(spec["vtl"]),
        tilt=float(spec.get("tilt", 0.0)), rate=float(spec.get("rate", 1.0)))


def default_config() -> dict[str, Any]:
    """Declared batch configuration (the canonical fixed input definition)."""
    return {
        "batch_id": "legal_aid_batch_v1",
        "seed": 20261204,
        "sample_rate": 16000,
        "frame_length_samples": 400,
        "frame_shift_samples": 160,
        "n_mfcc": 13,
        "n_mels": 40,
        "channels": [
            {"id": "phone_narrowband", "label": "电话窄带",
             "bandwidth_hz": [300, 3400], "plosive_weight": 0.35,
             "hf_attenuates_plosives": True},
            {"id": "desktop_mic", "label": "桌面麦克风",
             "bandwidth_hz": [80, 8000], "plosive_weight": 1.0,
             "hf_attenuates_plosives": False},
            {"id": "network_compressed", "label": "压缩网络",
             "bandwidth_hz": [80, 6800], "plosive_weight": 1.0,
             "hf_attenuates_plosives": False},
        ],
        "speakers": [
            {"id": "C01", "name": "咨询人C01", "f0_hz": 116.0, "vtl": 1.06,
             "tilt": -0.06, "rate": 0.97},
            {"id": "C02", "name": "咨询人C02", "f0_hz": 158.0, "vtl": 0.99,
             "tilt": 0.02, "rate": 1.02},
            {"id": "C03", "name": "咨询人C03", "f0_hz": 206.0, "vtl": 0.92,
             "tilt": 0.07, "rate": 1.00},
            {"id": "C04", "name": "咨询人C04", "f0_hz": 172.0, "vtl": 0.96,
             "tilt": -0.01, "rate": 1.03},
        ],
        "thresholds": {
            # Pairwise matrix three-tier rule (cosine of the CMN-whitened
            # pooled embedding).  Scores are on the z-pooled cosine scale.
            "accept_cos": 0.70,
            "review_cos": 0.40,
            # Recording-level candidate verification requires a clear margin.
            "candidate_margin_min": 0.05,
            "candidate_accept_cos": 0.55,
            # Phoneme checker gates.
            "flag_confidence": 0.55,
            "guard_posterior": 0.78,
            "cosine_beta": 12.0,
            "omit_rel_min_rms": 0.08,
            "omit_dref": 0.60,
            "omit_plosive_rms": 0.05,
            "omit_plosive_dref": 0.95,
            "sub_cos_margin": 0.12,
            "sub_cos_best": 0.70,
            "sub_cos_target_max": 0.82,
            "sub_spec_dev": 0.35,
            "sub_spec_cos": 0.85,
            "amb_score_min": 0.60,
            "amb_weak_rms_mean": 0.55,
            "amb_weak_dref": 0.15,
        },
        "reference_text": REFERENCE_TEXT,
        "sentences": SENTENCES,
        "recordings": [
            {"id": "REF-C01", "role": "reference", "speaker": "C01",
             "channel": "desktop_mic", "text": REFERENCE_TEXT, "errors": []},
            {"id": "REF-C02", "role": "reference", "speaker": "C02",
             "channel": "desktop_mic", "text": REFERENCE_TEXT, "errors": []},
            {"id": "REF-C03", "role": "reference", "speaker": "C03",
             "channel": "desktop_mic", "text": REFERENCE_TEXT, "errors": []},
            {"id": "REF-C04", "role": "reference", "speaker": "C04",
             "channel": "desktop_mic", "text": REFERENCE_TEXT, "errors": []},
            {"id": "Q-C01-phone", "role": "query", "speaker": "C01",
             "channel": "phone_narrowband", "text": SENTENCES["A"],
             "errors": [
                 {"word": "合同", "syllable": 1, "component": "final",
                  "kind": "substitution", "actual": "ing",
                  "note": "目标韵 ong 被替换为 ing（后鼻韵替换）"}]},
            {"id": "Q-C01-desk", "role": "query", "speaker": "C01",
             "channel": "desktop_mic", "text": SENTENCES["B"],
             "errors": [
                 {"word": "还款", "syllable": 1, "component": "initial",
                  "kind": "omission",
                  "note": "款 k 爆破声母整段遗漏"}]},
            {"id": "Q-C01-net", "role": "query", "speaker": "C01",
             "channel": "network_compressed", "text": SENTENCES["C"],
             "errors": [
                 {"word": "赔偿", "syllable": 1, "component": "initial",
                  "kind": "substitution", "actual": "c",
                  "note": "偿 ch 替换为 c（卷舌/平舌）"}]},
            {"id": "Q-C02-phone", "role": "query", "speaker": "C02",
             "channel": "phone_narrowband", "text": SENTENCES["D"],
             "errors": [
                 {"word": "噪音", "syllable": 0, "component": "final",
                  "kind": "ambiguous",
                  "note": "噪 ao 韵发音含混（频谱模糊）"}]},
            {"id": "Q-C02-desk", "role": "query", "speaker": "C02",
             "channel": "desktop_mic", "text": SENTENCES["E"],
             "errors": [
                 {"word": "费用", "syllable": 0, "component": "initial",
                  "kind": "substitution", "actual": "h",
                  "note": "费 f 替换为 h（唇齿/舌根擦音）"}]},
            {"id": "Q-C02-net", "role": "query", "speaker": "C02",
             "channel": "network_compressed", "text": SENTENCES["F"],
             "errors": [
                 {"word": "决定", "syllable": 1, "component": "final",
                  "kind": "omission",
                  "note": "定 ing 鼻韵尾整段遗漏（压缩网络信道，句末长音）"}]},
            {"id": "Q-C03-phone", "role": "query", "speaker": "C03",
             "channel": "phone_narrowband", "text": SENTENCES["G"],
             "errors": [
                 {"word": "医疗", "syllable": 1, "component": "initial",
                  "kind": "substitution", "actual": "n",
                  "note": "疗 l 替换为 n（边音/鼻音）"}]},
            {"id": "Q-C03-desk", "role": "query", "speaker": "C03",
             "channel": "desktop_mic", "text": SENTENCES["H"],
             "errors": [
                 {"word": "起诉", "syllable": 1, "component": "initial",
                  "kind": "ambiguous",
                  "note": "诉 s 擦音含混（能量散弱）"}]},
            {"id": "Q-C03-net", "role": "query", "speaker": "C03",
             "channel": "network_compressed", "text": SENTENCES["I"],
             "errors": [
                 {"word": "仲裁", "syllable": 0, "component": "initial",
                  "kind": "substitution", "actual": "z",
                  "note": "仲 zh 替换为 z（卷舌/平舌）"}]},
            {"id": "Q-C04-phone", "role": "query", "speaker": "C04",
             "channel": "phone_narrowband", "text": SENTENCES["J"],
             "errors": [],
             "note": "干净对照录音：含正常电话信道爆破音 t"},
            {"id": "Q-C04-desk", "role": "query", "speaker": "C04",
             "channel": "desktop_mic", "text": SENTENCES["E"],
             "errors": [
                 {"word": "承担", "syllable": 1, "component": "final",
                  "kind": "ambiguous",
                  "note": "担 an 鼻韵含混"}]},
            {"id": "Q-C04-net", "role": "query", "speaker": "C04",
             "channel": "network_compressed", "text": SENTENCES["D"],
             "errors": [
                 {"word": "处理", "syllable": 1, "component": "initial",
                  "kind": "substitution", "actual": "n",
                  "note": "理 l 替换为 n（边音/鼻音，网络信道）"}]},
        ],
    }


def load_config(path: str | Path) -> dict[str, Any]:
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def write_config_template(path: str | Path) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(default_config(), handle, ensure_ascii=False, indent=2, sort_keys=False)
        handle.write("\n")


def _recording_rng(seed: int, rec_id: str) -> np.random.Generator:
    digest = hashlib.sha256(f"{seed}:{rec_id}".encode("utf-8")).digest()
    stream_seed = int.from_bytes(digest[:8], "little")
    return np.random.default_rng(stream_seed)


def _slot_hops(symbol: str, speaker: SpeakerParams, rng: np.random.Generator,
               hop_seconds: float) -> int:
    if symbol in ("b", "p", "d", "t", "g", "k"):
        base = 0.105
    elif symbol in ("z", "c", "zh", "ch", "j", "q"):
        base = 0.15
    elif symbol in ("f", "s", "sh", "x", "h"):
        base = 0.13
    elif symbol in ("m", "n", "l", "r", "y", "w"):
        base = 0.105
    else:
        base = 0.17 if len(symbol) <= 2 else 0.21
    base /= speaker.rate
    hops = int(round(base / hop_seconds)) + int(rng.integers(-1, 2))
    return max(4, hops)


def _resolve_error_tokens(symbols: list[str], tokens, error_specs: list[dict]):
    """Map each injected error spec to a flat phoneme token index."""
    resolved = []
    for spec in error_specs:
        matches = [tok for tok in tokens
                   if tok.word == spec["word"]
                   and tok.syllable_index == int(spec["syllable"])
                   and tok.component == spec["component"]]
        if not matches:
            raise KeyError(
                f"error spec {spec!r} does not match any phoneme token "
                f"(word={spec.get('word')}, syllable={spec.get('syllable')}, "
                f"component={spec.get('component')})")
        tok = matches[0]
        resolved.append({**spec, "phone_index": tok.index, "target_phone": tok.symbol})
    return resolved


def build_timeline(text: str, config: dict[str, Any], speaker: SpeakerParams,
                   rng: np.random.Generator, error_specs: list[dict] | None = None
                   ) -> tuple[np.ndarray, list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Build the hop-aligned clean mix and the per-phone grid for ``text``.

    Returns ``(clean_audio, phoneme_annotations, resolved_errors)``.  The audio
    is the concatenated phoneme/pause/leading/trailing pieces at exact
    hop-aligned sample boundaries (no speaker coloration or channel applied).
    """
    sr = int(config["sample_rate"])
    frame_shift = int(config["frame_shift_samples"])
    hop = frame_shift
    hop_seconds = hop / sr

    symbols, tokens = expand_text(text)
    resolved_errors = _resolve_error_tokens(symbols, tokens, error_specs or [])
    error_by_index = {e["phone_index"]: e for e in resolved_errors}

    lead_hops = int(rng.integers(18, 28))
    trail_hops = int(rng.integers(22, 34))
    pause_hops_between_words = {
        wi: int(rng.integers(9, 17)) for wi in range(len({t.word_index for t in tokens}))
    }

    pieces: list[np.ndarray] = []
    phoneme_annotations: list[dict[str, Any]] = []
    pause_annotations: list[dict[str, Any]] = []
    cursor = 0

    lead = np.zeros(lead_hops * hop, dtype=np.float64)
    pieces.append(lead)
    cursor += lead.size

    for tok_index, tok in enumerate(tokens):
        hops = _slot_hops(tok.symbol, speaker, rng, hop_seconds)
        n_samples = hops * hop
        err = error_by_index.get(tok.index)
        if err is not None and err["kind"] == "omission":
            clip = np.zeros(n_samples, dtype=np.float64)
        elif err is not None and err["kind"] == "substitution":
            clip = render_phone(err["actual"], n_samples, sr, speaker, rng)
        elif err is not None and err["kind"] == "ambiguous":
            clip = render_phone(tok.symbol, n_samples, sr, speaker, rng, ambiguous=True)
        else:
            clip = render_phone(tok.symbol, n_samples, sr, speaker, rng)
        start_sample = cursor
        end_sample = cursor + n_samples
        pieces.append(clip)
        phoneme_annotations.append({
            "index": tok.index,
            "symbol": tok.symbol,
            "word": tok.word,
            "word_index": tok.word_index,
            "syllable_index": tok.syllable_index,
            "component": tok.component,
            "tone": tok.tone,
            "start_sample": start_sample,
            "end_sample": end_sample,
            "start_frame": start_sample // frame_shift,
            "end_frame_exclusive": end_sample // frame_shift,
        })
        cursor = end_sample

        # Insert a pause after the last phone of each word except the final word.
        is_last_token = tok_index == len(tokens) - 1
        next_word_changed = (not is_last_token
                             and tokens[tok_index + 1].word_index != tok.word_index)
        last_token_of_word = is_last_token or next_word_changed
        if last_token_of_word and tok.word_index < max(t.word_index for t in tokens):
            p_hops = pause_hops_between_words[tok.word_index]
            p_n = p_hops * hop
            pieces.append(np.zeros(p_n, dtype=np.float64))
            pause_annotations.append({
                "after_word_index": tok.word_index,
                "start_sample": cursor,
                "end_sample": cursor + p_n,
                "duration_s": p_n / sr,
            })
            cursor += p_n

    trail = np.zeros(trail_hops * hop, dtype=np.float64)
    pieces.append(trail)
    cursor += trail.size

    clean = np.concatenate(pieces)
    peak = float(np.max(np.abs(clean))) + 1e-12
    clean = clean / peak * 0.97
    return clean, phoneme_annotations, pause_annotations, resolved_errors


def synthesize_recording(rec_cfg: dict[str, Any], config: dict[str, Any]
                        ) -> tuple[np.ndarray, dict[str, Any], dict[str, Any]]:
    """Synthesise one recording; returns channel-processed float audio + annotation."""
    sr = int(config["sample_rate"])
    frame_shift = int(config["frame_shift_samples"])
    speaker_spec = next(s for s in config["speakers"] if s["id"] == rec_cfg["speaker"])
    speaker = _speaker_params(speaker_spec)
    rng = _recording_rng(int(config["seed"]), rec_cfg["id"])

    text = rec_cfg["text"]
    clean, phoneme_annotations, pause_annotations, resolved_errors = build_timeline(
        text, config, speaker, rng, rec_cfg.get("errors", []))
    clean = apply_speaker_coloration(clean, sr, speaker)
    peak = float(np.max(np.abs(clean))) + 1e-12
    clean = clean / peak * 0.97

    channel_rng = _recording_rng(int(config["seed"]) ^ 0x9E3779B9, rec_cfg["id"] + ":channel")
    audio = apply_channel(clean, rec_cfg["channel"], sr, channel_rng)

    gt_errors = []
    for err in resolved_errors:
        ann = phoneme_annotations[err["phone_index"]]
        gt_errors.append({
            "error_id": f"{rec_cfg['id']}-E{len(gt_errors) + 1:02d}",
            "kind": err["kind"],
            "phone_index": err["phone_index"],
            "target_phone": err["target_phone"],
            "actual_phone": err.get("actual"),
            "word": err["word"],
            "note": err.get("note", ""),
            "channel": rec_cfg["channel"],
            "start_sample": ann["start_sample"],
            "end_sample": ann["end_sample"],
            "start_frame": ann["start_frame"],
            "end_frame_exclusive": ann["end_frame_exclusive"],
        })

    annotation = {
        "recording_id": rec_cfg["id"],
        "batch_id": config["batch_id"],
        "speaker_id": rec_cfg["speaker"],
        "role": rec_cfg["role"],
        "channel": rec_cfg["channel"],
        "text": text,
        "sample_rate": sr,
        "frame_length_samples": int(config["frame_length_samples"]),
        "frame_shift_samples": frame_shift,
        "n_samples": int(audio.size),
        "duration_s": round(audio.size / sr, 6),
        "phonemes": phoneme_annotations,
        "pauses": pause_annotations,
        "ground_truth_errors": gt_errors,
        "plan_note": rec_cfg.get("note", ""),
    }
    embedded_meta = {
        "recording_id": rec_cfg["id"],
        "batch_id": config["batch_id"],
        "speaker_id": rec_cfg["speaker"],
        "channel": rec_cfg["channel"],
        "text": text,
        "sample_rate": sr,
        "frame_length_samples": int(config["frame_length_samples"]),
        "frame_shift_samples": frame_shift,
        "phoneme_count": len(phoneme_annotations),
        "phoneme_grid": [
            {"index": p["index"], "symbol": p["symbol"],
             "start_sample": p["start_sample"], "end_sample": p["end_sample"]}
            for p in phoneme_annotations
        ],
    }
    return audio, annotation, embedded_meta


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def generate_batch(config: dict[str, Any], out_dir: str | Path) -> Path:
    out_dir = Path(out_dir)
    for sub in BATCH_DIRS:
        (out_dir / sub).mkdir(parents=True, exist_ok=True)

    manifest_recordings = []
    for rec_cfg in config["recordings"]:
        audio, annotation, meta = synthesize_recording(rec_cfg, config)
        rec_id = rec_cfg["id"]
        audio_rel = f"audio/{rec_id}.wav"
        annot_rel = f"annotations/{rec_id}.json"
        write_wav(out_dir / audio_rel, audio, int(config["sample_rate"]), metadata=meta)
        with open(out_dir / annot_rel, "w", encoding="utf-8") as handle:
            json.dump(annotation, handle, ensure_ascii=False, indent=2, sort_keys=True)
            handle.write("\n")
        manifest_recordings.append({
            "id": rec_id,
            "role": rec_cfg["role"],
            "speaker_id": rec_cfg["speaker"],
            "channel": rec_cfg["channel"],
            "text": rec_cfg["text"],
            "audio_file": audio_rel,
            "annotation_file": annot_rel,
            "duration_s": annotation["duration_s"],
            "n_samples": annotation["n_samples"],
            "phoneme_count": len(annotation["phonemes"]),
            "injected_error_count": len(annotation["ground_truth_errors"]),
        })

    manifest = {
        "schema": "legal-aid-batch/1",
        "batch_id": config["batch_id"],
        "seed": int(config["seed"]),
        "sample_rate": int(config["sample_rate"]),
        "frame_length_samples": int(config["frame_length_samples"]),
        "frame_shift_samples": int(config["frame_shift_samples"]),
        "n_mfcc": int(config.get("n_mfcc", 13)),
        "n_mels": int(config.get("n_mels", 26)),
        "thresholds": copy.deepcopy(config["thresholds"]),
        "channels": copy.deepcopy(config["channels"]),
        "speakers": copy.deepcopy(config["speakers"]),
        "reference_text": config.get("reference_text", REFERENCE_TEXT),
        "dictionary": _dictionary_snapshot_safe(),
        "recordings": manifest_recordings,
    }
    with open(out_dir / "batch_manifest.json", "w", encoding="utf-8") as handle:
        json.dump(manifest, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")

    checksums: dict[str, str] = {}
    for path in sorted(p for p in out_dir.rglob("*") if p.is_file()
                       and p.name != "SHA256SUMS.json"):
        rel = path.relative_to(out_dir).as_posix()
        checksums[rel] = _sha256_file(path)
    with open(out_dir / "SHA256SUMS.json", "w", encoding="utf-8") as handle:
        json.dump(checksums, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")
    return out_dir


def _dictionary_snapshot_safe() -> dict[str, list[list]]:
    from .dictionary import dictionary_snapshot
    return dictionary_snapshot()
