"""From-scratch deterministic generation of clips, arrival snapshot and truth.

Generation rules (also recorded in ``data/generation_manifest.json``):

* Master seed (default :data:`adjudicator.config.MASTER_SEED`) derives every
  numpy random stream via ``numpy.random.SeedSequence`` and the canonical
  scorer init via :func:`adjudicator.model.init_scorer`; no network or external
  dataset is used.
* Six classes with five students each carry class/student feature biases and
  distinct effective/padding length profiles (C03 is the short-clip,
  high-padding class from the incident).
* The first 97 main clips are the explicit coverage grid covering
  effective:padding 1:1..1:8 and pad share 0%..70%.
* Every clip stores a unique id, student/class, ``n_foot``/``n_pad``, positive
  ``weight`` (份量权重), ``arrival_position`` in the snapshot, deterministic
  step features (pad rows zero) and a rule-derived training target.
* The arrival snapshot contains the canonical order and a fixed out-of-order
  permutation used by the input-scheme checks.
* Full-precision step-by-step truth (per-clip scores, canonical B4/W4 window
  gradients and update count) is produced by :mod:`adjudicator.reference`.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np

from . import RULES_VERSION
from .config import (ARRIVAL_SHUFFLE_STREAM, CLASS_IDS, CLASS_PROFILES,
                     COVERAGE_COMBOS, COVERAGE_REPLICAS, FEATURE_DIM,
                     MASTER_SEED, N_CLASSES, N_COVERAGE, N_COVERAGE_EXTRA,
                     N_MAIN_CLIPS,
                     N_STRESS_CLIPS, SCORER_SEED, STUDENTS_PER_CLASS,
                     validate_seed)
from .io_utils import sha256_file, write_json, write_jsonl
from .dataset import load_clips, load_snapshot, order_clips
from .reference import build_reference_truth, save_truth, reference_score
from .model import init_scorer


class ContentWorld:
    """Shared deterministic class/student/teacher structure for all clips."""

    def __init__(self, seed: int):
        rng = np.random.default_rng(np.random.SeedSequence([int(seed), 0xC04E]))
        self.class_bias = rng.normal(0.0, 0.6, size=(N_CLASSES, FEATURE_DIM)).astype(np.float32)
        self.student_bias = rng.normal(0.0, 0.3, size=(N_CLASSES * STUDENTS_PER_CLASS, FEATURE_DIM)).astype(np.float32)
        teacher = np.random.default_rng(np.random.SeedSequence([int(seed), 0x7EAC]))
        self.teacher_w = teacher.normal(0.0, 1.0 / np.sqrt(FEATURE_DIM), size=FEATURE_DIM).astype(np.float32)
        self.teacher_b = float(teacher.normal(0.0, 0.2))

    def class_index(self, class_id: str) -> int:
        return CLASS_IDS.index(class_id)

    def student_index(self, class_id: str, student_idx: int) -> int:
        return self.class_index(class_id) * STUDENTS_PER_CLASS + student_idx

    def make_features(self, seed: int, clip_seq: int, class_id: str,
                     student_idx: int, n_foot: int, n_pad: int) -> list[list[float]]:
        rng = np.random.default_rng(np.random.SeedSequence([int(seed), int(clip_seq), 0xFEA7]))
        ci = self.class_index(class_id)
        si = self.student_index(class_id, student_idx)
        base = self.class_bias[ci] + CLASS_PROFILES[class_id]["bias"] \
            + self.student_bias[si]
        foot = base[None, :] + rng.normal(0.0, 0.4, size=(n_foot, FEATURE_DIM)).astype(np.float32)
        pad = np.zeros((n_pad, FEATURE_DIM), dtype=np.float32)
        full = np.concatenate([foot, pad], axis=0) if n_pad else foot
        return full.tolist()

    def teacher_target(self, features: list[list[float]], n_foot: int) -> float:
        foot = np.asarray(features[:n_foot], dtype=np.float32)
        mean_vec = foot.mean(axis=0)
        value = float(np.tanh(float(mean_vec @ self.teacher_w) + self.teacher_b))
        return value


def _profile_lengths(rng: np.random.Generator, class_id: str) -> tuple[int, int]:
    prof = CLASS_PROFILES[class_id]
    e_lo, e_hi = prof["e_range"]
    n_foot = int(rng.integers(e_lo, e_hi + 1))
    q_lo, q_hi = prof["pad_share"]
    q = float(rng.uniform(q_lo, q_hi))
    # Choose n_pad so that pad share is close to q: P/(E+P)=q -> P=qE/(1-q).
    if q <= 0.0:
        n_pad = 0
    else:
        n_pad = int(round(q / (1.0 - q) * n_foot))
        n_pad = max(0, n_pad)
    return n_foot, n_pad


def _make_clip(world: ContentWorld, seed: int, seq: int, clip_id: str,
               class_id: str, student_idx: int, n_foot: int, n_pad: int,
               stratum: str, combo_tag: str | None, axis: str | None,
               weight_rng: np.random.Generator) -> dict:
    features = world.make_features(seed, seq, class_id, student_idx, n_foot, n_pad)
    target = world.teacher_target(features, n_foot)
    weight = float(weight_rng.uniform(0.5, 1.5))
    clip = {
        "clip_id": clip_id,
        "student_id": f"S_{class_id}_{student_idx:02d}",
        "class_id": class_id,
        "n_foot": int(n_foot),
        "n_pad": int(n_pad),
        "weight": round(weight, 6),
        "arrival_position": 0,  # assigned from snapshot below
        "target": round(target, 8),
        "features": features,
        "stratum": stratum,
    }
    if combo_tag is not None:
        clip["combo_tag"] = combo_tag
        clip["combo_axis"] = axis
    return clip


def generate_main_clips(seed: int, world: ContentWorld | None = None) -> list[dict]:
    world = world or ContentWorld(seed)
    weight_rng = np.random.default_rng(np.random.SeedSequence([seed, 0x7E10]))
    clips: list[dict] = []
    seq = 1
    # --- Explicit coverage grid block (first N_COVERAGE clips) -------------
    student_cycle = 0
    for combo in COVERAGE_COMBOS:
        for rep in range(COVERAGE_REPLICAS):
            class_id = CLASS_IDS[student_cycle % N_CLASSES]
            student_idx = (student_cycle // N_CLASSES) % STUDENTS_PER_CLASS
            student_cycle += 1
            clip_id = f"CLIP-{seq:06d}"
            clips.append(_make_clip(
                world, seed, seq, clip_id, class_id, student_idx,
                combo.n_foot, combo.n_pad, "coverage", combo.tag, combo.axis,
                weight_rng))
            seq += 1
    # Extra coverage clips with mixed valid combos to reach N_COVERAGE.
    extra_rng = np.random.default_rng(np.random.SeedSequence([seed, 0xE7A2]))
    for _ in range(N_COVERAGE_EXTRA):
        combo = COVERAGE_COMBOS[int(extra_rng.integers(0, len(COVERAGE_COMBOS)))]
        class_id = CLASS_IDS[int(extra_rng.integers(0, N_CLASSES))]
        student_idx = int(extra_rng.integers(0, STUDENTS_PER_CLASS))
        clip_id = f"CLIP-{seq:06d}"
        clips.append(_make_clip(
            world, seed, seq, clip_id, class_id, student_idx,
            combo.n_foot, combo.n_pad, "coverage_extra", combo.tag, combo.axis,
            weight_rng))
        seq += 1
    # --- Remaining fixed-sequence clips with class length/pad profiles ------
    profile_rng = np.random.default_rng(np.random.SeedSequence([seed, 0x9F0F]))
    class_weights = np.array([0.16, 0.17, 0.15, 0.17, 0.17, 0.18], dtype=np.float64)
    class_weights /= class_weights.sum()
    while seq <= N_MAIN_CLIPS:
        class_id = CLASS_IDS[int(profile_rng.choice(N_CLASSES, p=class_weights))]
        student_idx = int(profile_rng.integers(0, STUDENTS_PER_CLASS))
        n_foot, n_pad = _profile_lengths(profile_rng, class_id)
        clip_id = f"CLIP-{seq:06d}"
        clips.append(_make_clip(
            world, seed, seq, clip_id, class_id, student_idx,
            n_foot, n_pad, "main", None, None, weight_rng))
        seq += 1
    assert len(clips) == N_MAIN_CLIPS
    return clips


def generate_stress_clips(seed: int, world: ContentWorld | None = None,
                          n_stress: int = N_STRESS_CLIPS) -> list[dict]:
    world = world or ContentWorld(seed)
    rng = np.random.default_rng(np.random.SeedSequence([seed, 0x57E5]))
    weight_rng = np.random.default_rng(np.random.SeedSequence([seed, 0x5710]))
    clips: list[dict] = []
    for seq in range(1, n_stress + 1):
        class_id = CLASS_IDS[int(rng.integers(0, N_CLASSES))]
        student_idx = int(rng.integers(0, STUDENTS_PER_CLASS))
        n_foot = int(rng.integers(4, 15))
        # Deliberately include high-padding cases for the injection fixture.
        n_pad = int(rng.choice([0, 1, 2, 4, 6, 8, 12], p=[0.18, 0.16, 0.16, 0.16, 0.14, 0.12, 0.08]))
        clip_id = f"STRESS-{seq:04d}"
        clips.append(_make_clip(
            world, seed, seq, clip_id, class_id, student_idx,
            n_foot, n_pad, "stress", None, None, weight_rng))
    for position, clip in enumerate(clips):
        clip["arrival_position"] = position
    return clips


def build_arrival_snapshot(seed: int, clips: list[dict]) -> dict:
    ids = [c["clip_id"] for c in clips]
    canonical_rng = np.random.default_rng(np.random.SeedSequence([seed, 0x5A9E]))
    canonical_perm = canonical_rng.permutation(len(ids))
    order = [ids[int(i)] for i in canonical_perm]
    clips_by_id = {c["clip_id"]: c for c in clips}
    for position, clip_id in enumerate(order):
        clips_by_id[clip_id]["arrival_position"] = position
    oo_rng = np.random.default_rng(np.random.SeedSequence([seed, ARRIVAL_SHUFFLE_STREAM]))
    oo_perm = oo_rng.permutation(len(ids))
    out_of_order = [ids[int(i)] for i in oo_perm]
    return {
        "rules_version": RULES_VERSION,
        "seed": int(seed),
        "n_clips": len(ids),
        "order_rule": "SeedSequence([seed, 0x5A9E]) permutation of clip ids",
        "out_of_order_rule": "SeedSequence([seed, ARRIVAL_SHUFFLE_STREAM]) permutation",
        "order": order,
        "out_of_order_order": out_of_order,
        "positions": {cid: idx for idx, cid in enumerate(order)},
    }


def generate_all(data_dir: str | Path, seed: int = MASTER_SEED,
                 with_truth: bool = True) -> dict:
    seed = validate_seed(seed)
    data_dir = Path(data_dir)
    truth_dir = data_dir / "truth"
    truth_dir.mkdir(parents=True, exist_ok=True)

    world = ContentWorld(seed)
    main_clips = generate_main_clips(seed, world)
    stress_clips = generate_stress_clips(seed, world)
    snapshot = build_arrival_snapshot(seed, main_clips)

    clips_path = data_dir / "clips.jsonl"
    stress_path = data_dir / "stress_clips.jsonl"
    snap_path = data_dir / "arrival_snapshot.json"
    write_jsonl(clips_path, main_clips)
    write_jsonl(stress_path, stress_clips)
    write_json(snap_path, snapshot)

    truth_info: dict = {"generated": False}
    if with_truth:
        loaded = load_clips(clips_path)
        loaded_snap = load_snapshot(snap_path, loaded)
        ordered = order_clips(loaded, loaded_snap["order"])
        bundle = build_reference_truth(ordered, seed=SCORER_SEED)
        save_truth(bundle, truth_dir)

        stress_loaded = load_clips(stress_path)
        score_model = init_scorer(SCORER_SEED)
        stress_scores = {c["clip_id"]: reference_score(score_model, c) for c in stress_loaded}
        from .config import grade_from_score
        write_json(truth_dir / "stress_truth.json", {
            "scorer_seed": SCORER_SEED,
            "scores": stress_scores,
            "grades": {cid: grade_from_score(s) for cid, s in stress_scores.items()},
        })
        truth_info = {"generated": True, "score_count": len(bundle.scores),
                      "window_count": bundle.window_count,
                      "update_count": bundle.update_count,
                      "grad_matrix": str((truth_dir / "window_grads.npz").name)}

    combos_meta = [
        {"tag": c.tag, "n_foot": c.n_foot, "n_pad": c.n_pad, "axis": c.axis,
         "group": c.group, "pad_ratio": round(c.pad_ratio, 6),
         "foot_pad_ratio": c.foot_pad_ratio}
        for c in COVERAGE_COMBOS
    ]
    manifest = {
        "rules_version": RULES_VERSION,
        "generation_seed": seed,
        "scorer_seed": SCORER_SEED,
        "feature_dim": FEATURE_DIM,
        "n_main_clips": len(main_clips),
        "n_stress_clips": len(stress_clips),
        "n_classes": N_CLASSES,
        "students_per_class": STUDENTS_PER_CLASS,
        "class_ids": list(CLASS_IDS),
        "class_profiles": CLASS_PROFILES,
        "coverage_combos": combos_meta,
        "coverage_replicas_per_combo": COVERAGE_REPLICAS,
        "n_coverage": N_COVERAGE,
        "files": {
            "clips.jsonl": sha256_file(clips_path),
            "stress_clips.jsonl": sha256_file(stress_path),
            "arrival_snapshot.json": sha256_file(snap_path),
        },
        "truth": truth_info,
    }
    write_json(data_dir / "generation_manifest.json", manifest)
    return manifest
