"""Deterministic audiobook project generation, persistence, and timeline edits."""

from __future__ import annotations

import copy
import hashlib
import json
import math
import shutil
from pathlib import Path
from typing import Any, Iterable

import numpy as np

from .constants import (
    DEFAULT_CHAPTER_GAP_SECONDS,
    DEFAULT_FRAME_SIZE,
    DEFAULT_HOP_SIZE,
    DEFAULT_LEAD_IN_SECONDS,
    DEFAULT_SAMPLE_RATE,
    DEFAULT_SEED,
    DEFAULT_SPEECH_BAND_HZ,
    DEFAULT_TAIL_SECONDS,
    MASKING_METRIC,
    SCHEMA_VERSION,
)

VOICED_PHONEMES = ("AA", "AE", "AH", "AO", "EH", "ER", "IH", "IY", "OW", "UH", "UW")
UNVOICED_PHONEMES = ("F", "S", "SH", "T", "TH", "K", "P", "HH")

CHAPTER_SPECS = (
    {
        "title": "第一章 夜航",
        "music_density": 0.12,
        "music_level_dbfs": -35.0,
        "ambience_level_dbfs": -43.0,
        "target_dialogue_dbfs": -20.0,
        "accompaniment_max_dbfs": -30.0,
    },
    {
        "title": "第二章 潮汐图书馆",
        "music_density": 0.88,
        "music_level_dbfs": -21.0,
        "ambience_level_dbfs": -34.0,
        "target_dialogue_dbfs": -19.5,
        "accompaniment_max_dbfs": -27.5,
    },
    {
        "title": "第三章 纸上的风",
        "music_density": 0.24,
        "music_level_dbfs": -33.5,
        "ambience_level_dbfs": -41.0,
        "target_dialogue_dbfs": -21.0,
        "accompaniment_max_dbfs": -30.5,
    },
    {
        "title": "第四章 灯塔静默",
        "music_density": 0.94,
        "music_level_dbfs": -19.5,
        "ambience_level_dbfs": -32.0,
        "target_dialogue_dbfs": -20.5,
        "accompaniment_max_dbfs": -27.0,
    },
    {
        "title": "第五章 清晨索引",
        "music_density": 0.38,
        "music_level_dbfs": -31.0,
        "ambience_level_dbfs": -39.0,
        "target_dialogue_dbfs": -20.0,
        "accompaniment_max_dbfs": -29.5,
    },
)


def _json_ready(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): _json_ready(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_ready(item) for item in value]
    if isinstance(value, np.generic):
        return value.item()
    if isinstance(value, np.ndarray):
        return value.tolist()
    if isinstance(value, Path):
        return str(value)
    return value


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(_json_ready(value), handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")


def read_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def relative_path(path: Path, root: Path) -> str:
    return path.resolve().relative_to(root.resolve()).as_posix()


def array_sha256(array: np.ndarray) -> str:
    digest = hashlib.sha256()
    contiguous = np.ascontiguousarray(array)
    digest.update(str(contiguous.dtype).encode("ascii"))
    digest.update(str(contiguous.shape).encode("ascii"))
    digest.update(contiguous.tobytes())
    return digest.hexdigest()


def save_array(root: Path, path: Path, array: np.ndarray) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    np.save(path, np.asarray(array, dtype=np.float64), allow_pickle=False)
    return relative_path(path, root)


def load_array(root: Path, relative: str) -> np.ndarray:
    return np.load(root / relative, allow_pickle=False)


def _chapter_seed(seed: int, chapter_index: int, stream: int) -> np.random.Generator:
    return np.random.default_rng(np.random.SeedSequence([int(seed), chapter_index, stream]))


def _ms_to_samples(seconds: float, sample_rate: int) -> int:
    return max(1, int(round(float(seconds) * sample_rate)))


def _build_base_phonemes(
    rng: np.random.Generator, sample_rate: int, chapter_index: int
) -> list[dict[str, Any]]:
    count = 22 + (chapter_index % 4) * 3
    phonemes: list[dict[str, Any]] = []
    for index in range(count):
        if index and index % 7 == 0:
            duration_s = float(rng.uniform(0.045, 0.085))
            phonemes.append(
                {
                    "index": len(phonemes),
                    "phoneme": "SIL",
                    "kind": "silence",
                    "duration_s": duration_s,
                    "duration_samples": _ms_to_samples(duration_s, sample_rate),
                    "source": "natural_silence",
                }
            )
        if rng.random() < 0.27:
            phoneme = str(rng.choice(UNVOICED_PHONEMES))
            kind = "unvoiced"
            duration_s = float(rng.uniform(0.055, 0.115))
        else:
            phoneme = str(rng.choice(VOICED_PHONEMES))
            kind = "voiced"
            duration_s = float(rng.uniform(0.085, 0.185))
        phonemes.append(
            {
                "index": len(phonemes),
                "phoneme": phoneme,
                "kind": kind,
                "duration_s": duration_s,
                "duration_samples": _ms_to_samples(duration_s, sample_rate),
                "source": "phoneme",
            }
        )
    return phonemes


def _build_layout_marks(
    rng: np.random.Generator,
    base_phonemes: list[dict[str, Any]],
    sample_rate: int,
) -> list[dict[str, Any]]:
    spoken_indices = [
        int(item["index"]) for item in base_phonemes if item["kind"] != "silence"
    ]
    if not spoken_indices:
        return []
    candidate_positions = sorted(
        {
            spoken_indices[min(len(spoken_indices) - 1, max(0, len(spoken_indices) // 4))],
            spoken_indices[min(len(spoken_indices) - 1, max(0, len(spoken_indices) // 2))],
            spoken_indices[min(len(spoken_indices) - 1, max(0, (3 * len(spoken_indices)) // 4))],
        }
    )
    marks: list[dict[str, Any]] = []
    for number, after_phoneme in enumerate(candidate_positions, start=1):
        duration_s = float(rng.uniform(0.14, 0.30))
        marks.append(
            {
                "id": f"p{number:02d}",
                "after_phoneme": int(after_phoneme),
                "duration_s": duration_s,
                "duration_samples": _ms_to_samples(duration_s, sample_rate),
            }
        )
    return marks


def build_chapter_annotations(chapter: dict[str, Any]) -> dict[str, Any]:
    """Rebuild absolute phoneme/pause annotations from base units and layout marks."""

    sample_rate = int(chapter["sample_rate"])
    marks_by_position: dict[int, list[dict[str, Any]]] = {}
    for mark in chapter["layout_pause_marks"]:
        marks_by_position.setdefault(int(mark["after_phoneme"]), []).append(mark)

    annotations: list[dict[str, Any]] = []
    cursor = 0

    def append_annotation(
        phoneme: str,
        kind: str,
        duration_samples: int,
        source: str,
        layout_pause_id: str | None = None,
    ) -> None:
        nonlocal cursor
        start = cursor
        end = start + int(duration_samples)
        item: dict[str, Any] = {
            "index": len(annotations),
            "phoneme": phoneme,
            "kind": kind,
            "source": source,
            "start_sample": start,
            "end_sample": end,
            "start_s": start / sample_rate,
            "end_s": end / sample_rate,
            "duration_samples": int(duration_samples),
            "duration_s": int(duration_samples) / sample_rate,
        }
        if layout_pause_id is not None:
            item["layout_pause_id"] = layout_pause_id
        annotations.append(item)
        cursor = end

    for base in chapter["base_phonemes"]:
        append_annotation(
            str(base["phoneme"]),
            str(base["kind"]),
            int(base["duration_samples"]),
            str(base["source"]),
        )
        for mark in marks_by_position.get(int(base["index"]), []):
            append_annotation(
                "PAUSE",
                "silence",
                int(mark["duration_samples"]),
                "layout_pause",
                str(mark["id"]),
            )

    pauses = [
        {
            "id": item.get("layout_pause_id", f"silence_{item['index']}"),
            "source": item["source"],
            "start_sample": item["start_sample"],
            "end_sample": item["end_sample"],
            "start_s": item["start_s"],
            "end_s": item["end_s"],
            "duration_s": item["duration_s"],
        }
        for item in annotations
        if item["kind"] == "silence"
    ]
    return {
        "duration_samples": int(cursor),
        "duration_s": cursor / sample_rate,
        "phonemes": annotations,
        "pauses": pauses,
    }


def _render_phoneme(
    base: dict[str, Any],
    seed: int,
    chapter_index: int,
    sample_rate: int,
) -> np.ndarray:
    count = int(base["duration_samples"])
    if count <= 0 or base["kind"] == "silence":
        return np.zeros(max(0, count), dtype=np.float64)

    index = int(base["index"])
    rng = np.random.default_rng(
        np.random.SeedSequence([int(seed), chapter_index, 71, index])
    )
    t = np.arange(count, dtype=np.float64) / sample_rate
    edge = min(max(8, int(0.004 * sample_rate)), count // 2)
    envelope = np.ones(count, dtype=np.float64)
    if edge > 0:
        envelope[:edge] = np.linspace(0.0, 1.0, edge, endpoint=False) ** 2
        envelope[-edge:] = np.linspace(1.0, 0.0, edge, endpoint=False) ** 2

    if base["kind"] == "voiced":
        f0 = float(rng.uniform(105.0, 205.0))
        vibrato = 1.0 + 0.012 * np.sin(2.0 * np.pi * 5.0 * t + rng.uniform(0, 2 * np.pi))
        phase = 2.0 * np.pi * np.cumsum(f0 * vibrato) / sample_rate
        signal = np.zeros(count, dtype=np.float64)
        for harmonic in range(1, 9):
            frequency = harmonic * f0
            if frequency >= sample_rate / 2:
                break
            formant_weight = 0.35 + 0.65 * math.exp(
                -0.5 * ((frequency - 750.0) / 650.0) ** 2
            )
            signal += (formant_weight / harmonic) * np.sin(
                harmonic * phase + rng.uniform(-0.25, 0.25)
            )
        signal *= edge_envelope_modulation(signal, edge)
        signal /= max(1e-9, np.max(np.abs(signal)))
        signal *= float(rng.uniform(0.21, 0.31))
    else:
        noise = rng.standard_normal(count)
        noise = np.concatenate(([0.0], np.diff(noise)))
        noise /= max(1e-9, np.sqrt(np.mean(noise**2)))
        signal = noise * float(rng.uniform(0.045, 0.075))
    return signal * envelope


def edge_envelope_modulation(signal: np.ndarray, edge: int) -> np.ndarray:
    """A small deterministic timbral modulation that leaves edge fades intact."""

    if signal.size == 0:
        return signal
    count = signal.size
    t = np.linspace(0.0, 1.0, count, endpoint=False)
    contour = 0.88 + 0.12 * np.sin(np.pi * t)
    if edge > 0:
        return signal * contour
    return signal * contour


def _render_dialogue(
    chapter: dict[str, Any], annotations: dict[str, Any], seed: int
) -> np.ndarray:
    sample_rate = int(chapter["sample_rate"])
    seed = int(seed)
    chapter_index = int(chapter["index"])
    base_by_index = {int(item["index"]): item for item in chapter["base_phonemes"]}
    total = int(annotations["duration_samples"])
    dialogue = np.zeros(total, dtype=np.float64)
    for item in annotations["phonemes"]:
        if item["source"] != "phoneme":
            continue
        source_index = int(item.get("base_phoneme_index", -1))
        if source_index < 0:
            # Fallback for old manifests: locate by timing/kind/name.
            source_index = _find_base_phoneme_index(item, chapter, annotations)
        base = base_by_index[source_index]
        waveform = _render_phoneme(base, seed, chapter_index, sample_rate)
        start = int(item["start_sample"])
        end = min(total, start + waveform.size)
        dialogue[start:end] = waveform[: end - start]
    return dialogue


def _find_base_phoneme_index(
    annotation: dict[str, Any], chapter: dict[str, Any], annotations: dict[str, Any]
) -> int:
    # This fallback is deterministic and only used by an externally edited manifest.
    spoken = [
        item
        for item in annotations["phonemes"]
        if item["source"] in {"phoneme", "natural_silence"}
    ]
    for position, item in enumerate(spoken):
        if item["index"] == annotation["index"]:
            return int(chapter["base_phonemes"][position]["index"])
    return int(chapter["base_phonemes"][-1]["index"])


def _components_for_track(
    rng: np.random.Generator,
    *,
    track_name: str,
    target_dbfs: float,
    component_count: int,
    duration_samples: int,
    sample_rate: int,
    density: float,
) -> list[dict[str, Any]]:
    duration_s = duration_samples / sample_rate
    count = max(1, component_count)
    target_rms = 10.0 ** (float(target_dbfs) / 20.0)
    base_amplitude = target_rms * math.sqrt(2.0 / count)
    components: list[dict[str, Any]] = []
    low_band = density < 0.35
    for number in range(count):
        if low_band:
            frequency = float(rng.uniform(70.0, 260.0 if number % 3 else 520.0))
        else:
            frequency = float(rng.uniform(260.0, 3_550.0))
        start_s = float(rng.uniform(0.0, max(0.01, duration_s * 0.18)))
        end_s = float(rng.uniform(max(start_s + 0.2, duration_s * 0.72), duration_s))
        fade_s = float(rng.uniform(0.025, 0.16))
        amplitude = base_amplitude * float(rng.uniform(0.62, 1.34))
        components.append(
            {
                "track": track_name,
                "component": number,
                "frequency_hz": frequency,
                "amplitude": amplitude,
                "phase_radians": float(rng.uniform(0.0, 2.0 * np.pi)),
                "start_sample": int(round(start_s * sample_rate)),
                "end_sample": min(duration_samples, int(round(end_s * sample_rate))),
                "fade_samples": max(1, int(round(fade_s * sample_rate))),
            }
        )
    return components


def synthesize_components(
    components: Iterable[dict[str, Any]], length: int, sample_rate: int
) -> np.ndarray:
    """Synthesize a track from analytical sinusoidal component metadata."""

    output = np.zeros(int(length), dtype=np.float64)
    for component in components:
        start = max(0, int(component["start_sample"]))
        end = min(int(length), int(component["end_sample"]))
        if end <= start:
            continue
        count = end - start
        t = np.arange(start, end, dtype=np.float64) / sample_rate
        fade = min(int(component["fade_samples"]), max(1, count // 2))
        envelope = np.ones(count, dtype=np.float64)
        if fade > 0:
            ramp = 0.5 - 0.5 * np.cos(np.linspace(0.0, np.pi, fade, endpoint=False))
            envelope[:fade] = ramp
            envelope[-fade:] = np.minimum(envelope[-fade:], ramp[::-1])
        frequency = float(component["frequency_hz"])
        amplitude = float(component["amplitude"])
        phase = float(component["phase_radians"])
        output[start:end] += amplitude * envelope * np.sin(
            2.0 * np.pi * frequency * t + phase
        )
    return output


def _make_chapter_assets(
    manifest: dict[str, Any],
    chapter: dict[str, Any],
    root: Path,
) -> None:
    sample_rate = int(manifest["sample_rate"])
    seed = int(manifest["seed"])
    chapter_index = int(chapter["index"])
    annotations = build_chapter_annotations(chapter)

    # Add source indices to spoken annotations so pause edits never reorder phoneme audio.
    spoken_cursor = 0
    for item in annotations["phonemes"]:
        if item["source"] == "phoneme":
            item["base_phoneme_index"] = int(chapter["base_phonemes"][spoken_cursor]["index"])
            spoken_cursor += 1
        elif item["source"] == "natural_silence":
            item["base_phoneme_index"] = int(chapter["base_phonemes"][spoken_cursor]["index"])
            spoken_cursor += 1

    dialogue = _render_dialogue(chapter, annotations, seed)
    length = int(annotations["duration_samples"])
    chapter["duration_samples"] = length
    chapter["duration_s"] = length / sample_rate
    chapter["phonemes"] = annotations["phonemes"]
    chapter["pauses"] = annotations["pauses"]
    chapter["dialogue_path"] = save_array(
        root, root / "arrays" / f"{chapter['id']}_dialogue.npy", dialogue
    )

    density = float(chapter["music_density"])
    track_targets = [-24.0, -23.0] if density >= 0.5 else [-38.0, -39.0]
    track_counts = [max(4, int(8 + 18 * density)), max(3, int(4 + 16 * density))]
    music_tracks: list[dict[str, Any]] = []
    for track_number, (target, count) in enumerate(zip(track_targets, track_counts)):
        rng = _chapter_seed(seed, chapter_index, 100 + track_number)
        name = f"{chapter['id']}_music_{track_number}"
        components = _components_for_track(
            rng,
            track_name=name,
            target_dbfs=target,
            component_count=count,
            duration_samples=length,
            sample_rate=sample_rate,
            density=density,
        )
        track = synthesize_components(components, length, sample_rate)
        music_tracks.append(
            {
                "name": name,
                "path": save_array(root, root / "arrays" / f"{name}.npy", track),
                "target_dbfs": target,
                "components": components,
            }
        )
    chapter["music_tracks"] = music_tracks

    ambience_rng = _chapter_seed(seed, chapter_index, 140)
    ambience_target = float(chapter["ambience_level_dbfs"])
    ambience_components = _components_for_track(
        ambience_rng,
        track_name=f"{chapter['id']}_ambience_0",
        target_dbfs=ambience_target,
        component_count=7 if density >= 0.5 else 4,
        duration_samples=length,
        sample_rate=sample_rate,
        density=min(0.25, density),
    )
    ambience = synthesize_components(ambience_components, length, sample_rate)
    chapter["ambience_tracks"] = [
        {
            "name": f"{chapter['id']}_ambience_0",
            "path": save_array(
                root, root / "arrays" / f"{chapter['id']}_ambience_0.npy", ambience
            ),
            "target_dbfs": ambience_target,
            "components": ambience_components,
        }
    ]
    chapter["music_density"] = density
    chapter["branch_hint"] = "dense" if density >= 0.5 else "light"


def chapter_accompaniment(root: Path, chapter: dict[str, Any]) -> np.ndarray:
    tracks = list(chapter.get("music_tracks", [])) + list(
        chapter.get("ambience_tracks", [])
    )
    if not tracks:
        return np.zeros(int(chapter["duration_samples"]), dtype=np.float64)
    return np.sum(
        [load_array(root, str(track["path"])) for track in tracks],
        axis=0,
        dtype=np.float64,
    )


def recompute_timeline(manifest: dict[str, Any]) -> None:
    sample_rate = int(manifest["sample_rate"])
    lead = int(round(float(manifest["master"]["lead_in_s"]) * sample_rate))
    gap = int(round(float(manifest["master"]["chapter_gap_s"]) * sample_rate))
    tail = int(round(float(manifest["master"]["tail_s"]) * sample_rate))
    cursor = lead
    for chapter in manifest["chapters"]:
        length = int(chapter["duration_samples"])
        chapter["timeline"] = {
            "start_sample": cursor,
            "end_sample": cursor + length,
            "start_s": cursor / sample_rate,
            "end_s": (cursor + length) / sample_rate,
            "duration_samples": length,
            "duration_s": length / sample_rate,
        }
        cursor += length + gap
    total = (cursor - gap if manifest["chapters"] else lead) + tail
    manifest["master"]["length_samples"] = int(total)
    manifest["master"]["length_s"] = total / sample_rate


def _chapter_spec(chapter_index: int) -> dict[str, Any]:
    if chapter_index < len(CHAPTER_SPECS):
        return copy.deepcopy(CHAPTER_SPECS[chapter_index])
    base = copy.deepcopy(CHAPTER_SPECS[chapter_index % len(CHAPTER_SPECS)])
    base["title"] = f"第{chapter_index + 1}章 变奏"
    return base


def _build_manifest(seed: int, num_chapters: int, sample_rate: int) -> dict[str, Any]:
    chapters: list[dict[str, Any]] = []
    for chapter_index in range(num_chapters):
        spec = _chapter_spec(chapter_index)
        rng = _chapter_seed(seed, chapter_index, 7)
        base_phonemes = _build_base_phonemes(rng, sample_rate, chapter_index)
        layout_marks = _build_layout_marks(rng, base_phonemes, sample_rate)
        chapter = {
            "id": f"ch{chapter_index + 1:02d}",
            "index": chapter_index,
            "title": spec["title"],
            "sample_rate": sample_rate,
            "music_density": float(spec["music_density"]),
            "music_level_dbfs": float(spec["music_level_dbfs"]),
            "ambience_level_dbfs": float(spec["ambience_level_dbfs"]),
            "target_dialogue_dbfs": float(spec["target_dialogue_dbfs"]),
            "accompaniment_max_dbfs": float(spec["accompaniment_max_dbfs"]),
            "base_phonemes": base_phonemes,
            "layout_pause_marks": layout_marks,
        }
        chapters.append(chapter)
    return {
        "schema_version": SCHEMA_VERSION,
        "seed": int(seed),
        "sample_rate": int(sample_rate),
        "analysis": {
            "frame_size": DEFAULT_FRAME_SIZE,
            "hop_size": DEFAULT_HOP_SIZE,
            "speech_band_hz": list(DEFAULT_SPEECH_BAND_HZ),
            "masking_metric": MASKING_METRIC,
        },
        "master": {
            "lead_in_s": DEFAULT_LEAD_IN_SECONDS,
            "chapter_gap_s": DEFAULT_CHAPTER_GAP_SECONDS,
            "tail_s": DEFAULT_TAIL_SECONDS,
            "length_samples": 0,
            "length_s": 0.0,
        },
        "chapters": chapters,
    }


def generate_project(
    output_dir: str | Path,
    *,
    seed: int = DEFAULT_SEED,
    num_chapters: int = 5,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
    force: bool = False,
) -> Path:
    """Generate a deterministic project and return its manifest path."""

    root = Path(output_dir)
    if root.exists() and any(root.iterdir()) and not force:
        raise FileExistsError(
            f"{root} is not empty; pass force=True (CLI: --force) to replace it"
        )
    if force and root.exists():
        shutil.rmtree(root)
    root.mkdir(parents=True, exist_ok=True)
    (root / "arrays").mkdir(parents=True, exist_ok=True)
    (root / "results").mkdir(parents=True, exist_ok=True)

    manifest = _build_manifest(int(seed), int(num_chapters), int(sample_rate))
    for chapter in manifest["chapters"]:
        _make_chapter_assets(manifest, chapter, root)
    recompute_timeline(manifest)

    manifest_path = root / "manifest.json"
    write_json(manifest_path, manifest)
    return manifest_path


def load_project(project_dir: str | Path) -> tuple[Path, dict[str, Any]]:
    root = Path(project_dir).resolve()
    manifest = read_json(root / "manifest.json")
    return root, manifest


def save_project(project_dir: str | Path, manifest: dict[str, Any]) -> Path:
    root = Path(project_dir).resolve()
    manifest_path = root / "manifest.json"
    write_json(manifest_path, manifest)
    return manifest_path


def chapter_by_id(manifest: dict[str, Any], chapter_id: str) -> dict[str, Any]:
    for chapter in manifest["chapters"]:
        if chapter["id"] == chapter_id:
            return chapter
    raise KeyError(f"unknown chapter: {chapter_id}")


def apply_pause_edit(
    project_dir: str | Path,
    chapter_id: str,
    pause_id: str,
    duration_s: float,
    *,
    write: bool = True,
) -> dict[str, Any]:
    """Apply a layout pause duration edit and rebuild affected chapter assets.

    Returns the pre-edit manifest so callers can perform an incremental remix.
    """

    root, manifest = load_project(project_dir)
    old_manifest = copy.deepcopy(manifest)
    if duration_s < 0.0 or duration_s > 2.0:
        raise ValueError("pause duration must be between 0.0 and 2.0 seconds")
    chapter = chapter_by_id(manifest, chapter_id)
    mark = next(
        (item for item in chapter["layout_pause_marks"] if item["id"] == pause_id),
        None,
    )
    if mark is None:
        raise KeyError(f"unknown pause mark {pause_id!r} in {chapter_id}")
    mark["duration_s"] = float(duration_s)
    mark["duration_samples"] = _ms_to_samples(duration_s, int(manifest["sample_rate"]))
    _make_chapter_assets(manifest, chapter, root)
    recompute_timeline(manifest)
    if write:
        save_project(root, manifest)
    return old_manifest


def set_layout_pause_duration_in_memory(
    manifest: dict[str, Any],
    root: Path,
    chapter_id: str,
    pause_id: str,
    duration_s: float,
) -> None:
    chapter = chapter_by_id(manifest, chapter_id)
    mark = next(
        (item for item in chapter["layout_pause_marks"] if item["id"] == pause_id),
        None,
    )
    if mark is None:
        raise KeyError(f"unknown pause mark {pause_id!r} in {chapter_id}")
    mark["duration_s"] = float(duration_s)
    mark["duration_samples"] = _ms_to_samples(duration_s, int(manifest["sample_rate"]))
    _make_chapter_assets(manifest, chapter, root)
    recompute_timeline(manifest)


def rewrite_timeline(
    project_dir: str | Path, starts_s: dict[str, float]
) -> dict[str, Any]:
    """Apply explicit chapter start times while retaining deterministic gaps.

    The first supplied start anchors the master and later starts are honoured.
    Chapters absent from ``starts_s`` keep their computed sequential position.
    """

    root, manifest = load_project(project_dir)
    sample_rate = int(manifest["sample_rate"])
    old_manifest = copy.deepcopy(manifest)
    cursor = int(round(float(manifest["master"]["lead_in_s"]) * sample_rate))
    gap = int(round(float(manifest["master"]["chapter_gap_s"]) * sample_rate))
    for chapter in manifest["chapters"]:
        start = starts_s.get(chapter["id"])
        if start is not None:
            cursor = int(round(float(start) * sample_rate))
        chapter["timeline"] = {
            "start_sample": cursor,
            "end_sample": cursor + int(chapter["duration_samples"]),
            "start_s": cursor / sample_rate,
            "end_s": (cursor + int(chapter["duration_samples"])) / sample_rate,
            "duration_samples": int(chapter["duration_samples"]),
            "duration_s": int(chapter["duration_samples"]) / sample_rate,
        }
        cursor = int(chapter["timeline"]["end_sample"]) + gap
    tail = int(round(float(manifest["master"]["tail_s"]) * sample_rate))
    total = max(
        [int(chapter["timeline"]["end_sample"]) for chapter in manifest["chapters"]]
        + [0]
    ) + tail
    manifest["master"]["length_samples"] = int(total)
    manifest["master"]["length_s"] = total / sample_rate
    save_project(root, manifest)
    return old_manifest


def iter_chapter_arrays(root: Path, manifest: dict[str, Any]):
    for chapter in manifest["chapters"]:
        yield chapter["id"], load_array(root, chapter["dialogue_path"])
        for track in chapter.get("music_tracks", []) + chapter.get("ambience_tracks", []):
            yield track["name"], load_array(root, track["path"])
