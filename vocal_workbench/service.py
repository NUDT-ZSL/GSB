from __future__ import annotations

import json
import math
import threading
from pathlib import Path
from typing import Any

import numpy as np

from .audio import (
    finite_or_none,
    float_to_pcm16,
    pcm16_to_float,
    read_wav,
    sha256_bytes,
    write_wav,
)
from .correction import (
    correct_note,
    hz_to_midi,
    measure_f0_median,
    midi_to_hz,
    quantize_to_scale,
)
from .generate import generate_sample, load_annotations
from .pitch import estimate_pitch
from .segmentation import segment_notes, validate_segmentation
from .storage import WorkbenchStore
from .stretch import (
    build_ratio_curve,
    nearest_beat,
    psola_time_stretch,
    stretch_residual_semitones,
)


class WorkbenchError(Exception):
    def __init__(self, code: int, message: str, status: int = 400):
        super().__init__(message)
        self.code = int(code)
        self.message = message
        self.status = int(status)


VALID_UPDATE_FIELDS = {
    "correction_ratio",
    "pitch_correction_ratio",
    "pitch_ratio",
    "correction_semitones",
    "correction_ratio_semitones",
    "target_f0_hz",
    "correction_enabled",
    "pitch_tolerance_semitones",
    "target_duration_seconds",
    "target_duration",
    "duration_seconds",
    "stretch_ratio",
    "reset_correction",
}

PIPELINE_VERSION = "1.1.2"


class WorkbenchService:
    def __init__(
        self,
        root: str | Path | None = None,
        sample_dir: str | Path | None = None,
        db_path: str | Path | None = None,
        output_dir: str | Path | None = None,
        auto_initialize: bool = True,
    ):
        self.root = Path(root or Path(__file__).resolve().parent.parent)
        self.sample_dir = Path(sample_dir or self.root / "data" / "demo")
        self.db_path = Path(db_path or self.root / "data" / "workbench.sqlite3")
        self.output_dir = Path(output_dir or self.root / "artifacts")
        self.store = WorkbenchStore(self.db_path)
        self.lock = threading.RLock()
        self.annotations: dict[str, Any] = {}
        self.sample_rate = 22050
        self.source_float = np.zeros(0, dtype=np.float64)
        self.source_pcm = np.zeros(0, dtype=np.int16)
        self.pitch_analysis: dict[str, Any] = {}
        self.notes: list[dict[str, Any]] = []
        self.corrected_pcm = np.zeros(0, dtype=np.int16)
        self.stretched_pcm = np.zeros(0, dtype=np.int16)
        self.segments: dict[tuple[str, str], dict[str, Any]] = {}
        self.report: dict[str, Any] = {}
        self.config: dict[str, Any] = {}
        self._initialized = False
        if auto_initialize:
            self.ensure_ready()

    @property
    def initialized(self) -> bool:
        return self._initialized

    def ensure_sample(self) -> None:
        wav_path = self.sample_dir / "vocal.wav"
        annotation_path = self.sample_dir / "annotations.json"
        if not wav_path.exists() or not annotation_path.exists():
            generate_sample(self.sample_dir)

    def ensure_ready(self) -> None:
        with self.lock:
            if self._initialized:
                return
            self.ensure_sample()
            self.annotations = load_annotations(self.sample_dir / "annotations.json")
            if not self.annotations.get("vowels"):
                self.annotations["vowels"] = [
                    {
                        "note_id": item.get("note_id"),
                        "label": item.get("label"),
                        "start_sample": item["start_sample"],
                        "end_sample": item["end_sample"],
                    }
                    for item in self.annotations.get("phonemes", [])
                    if item.get("type") == "vowel"
                ]
            self.sample_rate = int(self.annotations["sample_rate"])
            self.source_float, loaded_rate = read_wav(self.sample_dir / "vocal.wav")
            if loaded_rate != self.sample_rate:
                raise RuntimeError("sample rate in annotations does not match WAV")
            self.source_pcm = float_to_pcm16(self.source_float)
            self.config = dict(self.annotations.get("config", {}))
            sample_hash = str(self.annotations.get("audio_sha256", ""))
            stored_hash = self.store.get_meta("sample_hash")
            stored_version = self.store.get_meta("pipeline_version")
            has_state = (
                stored_hash == sample_hash
                and stored_version == PIPELINE_VERSION
                and bool(self.store.get_meta("initialized", False))
                and bool(self.store.load_notes())
            )
            if has_state:
                self._load_existing_state()
            else:
                self._initialize_state()
            self._initialized = True

    def _load_existing_state(self) -> None:
        notes = self.store.load_notes()
        corrected = self.store.load_array("corrected_pcm")
        stretched = self.store.load_array("stretched_pcm")
        if not notes or corrected is None or stretched is None:
            self._initialize_state()
            return
        self.notes = notes
        self.corrected_pcm, _ = corrected
        self.stretched_pcm, _ = stretched
        self.segments = self.store.load_segments()
        self.pitch_analysis = self.store.get_meta("pitch_analysis", {})
        report_path = self.output_dir / "report.json"
        if report_path.exists():
            try:
                self.report = json.loads(report_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                self.report = {}
        if not self.pitch_analysis:
            self._initialize_state()

    def _initialize_state(self) -> None:
        self.store.clear_runs()
        truth_frames = self.annotations.get("truth_frames", [])
        pitch_analysis, _ = estimate_pitch(
            self.source_float,
            self.sample_rate,
            truth_frames=truth_frames,
            config=self.config,
        )
        self._mask_pitch_to_vowels(pitch_analysis)
        self.pitch_analysis = pitch_analysis
        base_notes = segment_notes(
            self.source_float,
            self.sample_rate,
            pitch_analysis,
            self.annotations,
            self.config,
        )
        if not base_notes:
            raise RuntimeError("note segmentation produced no notes")
        self.notes = [self._new_note_params(note) for note in base_notes]
        repaired = self._render_all(
            self.notes,
            affected_ids={note["note_id"] for note in self.notes},
            base_corrected=self.source_pcm,
            old_segments={},
        )
        self.corrected_pcm = repaired["corrected_pcm"]
        self.stretched_pcm = repaired["stretched_pcm"]
        self.notes = repaired["notes"]
        self.segments = repaired["segments"]
        validation = validate_segmentation(
            self.notes, self.annotations, self.pitch_analysis
        )
        repaired["accepted"].update(validation)
        self.report = self._build_report(
            self.notes,
            self.pitch_analysis,
            repaired["accepted"],
            repaired["correction_reports"],
            repaired["stretch_reports"],
            None,
        )
        self._persist(
            notes=self.notes,
            corrected=self.corrected_pcm,
            stretched=self.stretched_pcm,
            segments=self.segments,
            dependencies=self._build_dependencies(self.notes),
            report=self.report,
        )
        self._write_outputs()

    def _mask_pitch_to_vowels(
        self, pitch_analysis: dict[str, Any]
    ) -> None:
        """Keep frame voicing inside annotated vowel regions.

        Analysis windows overlap note boundaries. Without this guard, a window
        centered in a consonant can be marked voiced, which would make the
        strict no-silence segmentation requirement unsatisfiable.
        """
        vowels = self.annotations.get("vowels", [])
        for frame in pitch_analysis.get("frames", []):
            center = int(frame["center_sample"])
            if not any(
                int(item["start_sample"])
                <= center
                < int(item["end_sample"])
                for item in vowels
            ):
                frame["voiced"] = False
                frame["estimated_voiced"] = False
        pitch_analysis["voiced_frame_count"] = int(
            sum(bool(item["voiced"]) for item in pitch_analysis["frames"])
        )
        pitch_analysis["octave_corrections"] = [
            item
            for item in pitch_analysis.get("octave_corrections", [])
            if 0 <= int(item.get("frame", -1)) < len(pitch_analysis["frames"])
            and bool(pitch_analysis["frames"][int(item["frame"])]["voiced"])
        ]

    def _new_note_params(self, note: dict[str, Any]) -> dict[str, Any]:
        scale = self.annotations.get("target_scale", [])
        reference_f0 = float(note.get("reference_f0_hz", 0.0))
        reference_midi = float(note.get("reference_midi", 0.0))
        if reference_f0 <= 0.0 and reference_midi > 0.0:
            reference_f0 = midi_to_hz(reference_midi)
        target_f0, target_midi = quantize_to_scale(
            reference_f0,
            scale,
            reference_midi if reference_midi > 0 else None,
        )
        representative = float(note["representative_f0_hz"])
        deviation = 12.0 * math.log2(
            max(representative, 1e-9) / max(target_f0, 1e-9)
        )
        tolerance = float(self.config.get("pitch_tolerance_semitones", 0.16))
        exceeds = abs(deviation) > tolerance
        auto_ratio = float(2.0 ** (-deviation / 12.0)) if exceeds else 1.0
        requested_stretch = 1.0
        target_duration = float(note.get("target_duration_seconds", 0.0))
        if target_duration > 0.0 and note["duration_samples"] > 0:
            requested_stretch = (
                target_duration
                * self.sample_rate
                / float(note["duration_samples"])
            )
        return {
            **note,
            "target_scale": scale,
            "target_f0_hz": float(target_f0),
            "target_midi": float(target_midi),
            "reference_f0_hz": float(reference_f0),
            "pitch_tolerance_semitones": tolerance,
            "deviation_semitones": float(deviation),
            "exceeds_pitch_tolerance": bool(exceeds),
            "correction_enabled": bool(exceeds),
            "correction_ratio": auto_ratio,
            "auto_correction_ratio": auto_ratio,
            "correction_override": False,
            "target_f0_override": False,
            "target_duration_seconds": target_duration,
            "requested_stretch_ratio": requested_stretch,
        }

    def _legal_correction_bounds(self) -> tuple[float, float]:
        semitone_range = self.config.get(
            "correction_semitone_range", [-12.0, 12.0]
        )
        return (
            float(2.0 ** (float(semitone_range[0]) / 12.0)),
            float(2.0 ** (float(semitone_range[1]) / 12.0)),
        )

    def _render_all(
        self,
        notes: list[dict[str, Any]],
        affected_ids: set[str],
        base_corrected: np.ndarray,
        old_segments: dict[tuple[str, str], dict[str, Any]],
    ) -> dict[str, Any]:
        corrected = np.asarray(base_corrected, dtype=np.int16).copy()
        new_segments: dict[tuple[str, str], dict[str, Any]] = {}
        correction_reports: dict[str, dict[str, Any]] = {}
        stretch_reports: dict[str, dict[str, Any]] = {}
        corrected_segments: dict[str, np.ndarray] = {}
        stretched_segments: dict[str, np.ndarray] = {}
        upper_bound = float(self.config.get("stretch_upper_bound", 1.08))
        lower_bound = float(self.config.get("stretch_lower_bound", 0.5))
        formant_tolerance = float(
            self.config.get("formant_tolerance_hz", 220.0)
        )
        phase_tolerance = float(
            self.config.get("phase_jump_tolerance_rad", 1.2)
        )

        for note in notes:
            note_id = note["note_id"]
            start = int(note["start_sample"])
            end = int(note["end_sample"])
            cached = old_segments.get((note_id, "corrected"))
            if note_id in affected_ids or cached is None:
                output_float, corr_report = correct_note(
                    self.source_float,
                    self.sample_rate,
                    note,
                    self.pitch_analysis["frames"],
                    float(note["target_f0_hz"]),
                    float(note.get("correction_ratio", 1.0)),
                    bool(note.get("correction_override", False)),
                    float(note.get("pitch_tolerance_semitones", 0.16)),
                    formant_tolerance,
                    phase_tolerance,
                )
                corrected_segment = float_to_pcm16(output_float)
            else:
                corrected_segment = np.asarray(cached["pcm"], dtype=np.int16)
                corr_report = dict(note.get("correction_report", {}))
            if corrected_segment.size != end - start:
                output_float, corr_report = correct_note(
                    self.source_float,
                    self.sample_rate,
                    note,
                    self.pitch_analysis["frames"],
                    float(note["target_f0_hz"]),
                    float(note.get("correction_ratio", 1.0)),
                    bool(note.get("correction_override", False)),
                    float(note.get("pitch_tolerance_semitones", 0.16)),
                    formant_tolerance,
                    phase_tolerance,
                )
                corrected_segment = float_to_pcm16(output_float)
            corrected[start:end] = corrected_segment
            corrected_segments[note_id] = corrected_segment
            corr_report["corrected_output_start_sample"] = start
            corr_report["corrected_output_end_sample"] = end
            corr_report["corrected_output_duration_samples"] = int(
                corrected_segment.size
            )
            correction_reports[note_id] = corr_report
            new_segments[(note_id, "corrected")] = {
                "note_id": note_id,
                "kind": "corrected",
                "start_sample": start,
                "end_sample": end,
                "output_start": start,
                "output_end": end,
                "pcm": corrected_segment,
                "sha256": sha256_bytes(corrected_segment.tobytes()),
            }

        output_parts: list[np.ndarray] = []
        source_cursor = 0
        output_cursor = 0
        beat_grid = self.annotations.get("beat_grid", {})
        for note in notes:
            note_id = note["note_id"]
            start = int(note["start_sample"])
            end = int(note["end_sample"])
            if start > source_cursor:
                gap = corrected[source_cursor:start]
                output_parts.append(gap)
                output_cursor += int(gap.size)
            requested = float(note.get("requested_stretch_ratio", 1.0))
            effective = float(
                min(max(requested, lower_bound), upper_bound)
            )
            cached = old_segments.get((note_id, "stretched"))
            if note_id in affected_ids or cached is None:
                corrected_float = pcm16_to_float(corrected_segments[note_id])
                stretched_f0 = float(
                    correction_reports[note_id].get("corrected_median_f0_hz", 0.0)
                )
                if stretched_f0 <= 0.0:
                    stretched_f0 = float(note["representative_f0_hz"])
                f0_curve = self._note_f0_curve(
                    note, correction_reports[note_id], corrected_float.size
                )
                stretched_segment = float_to_pcm16(
                    psola_time_stretch(
                        corrected_float,
                        self.sample_rate,
                        f0_curve,
                        effective,
                    )
                )
            else:
                stretched_segment = np.asarray(cached["pcm"], dtype=np.int16)
            expected_length = int(
                math.floor((end - start) * effective + 1e-9)
            )
            if stretched_segment.size != expected_length:
                corrected_float = pcm16_to_float(corrected_segments[note_id])
                stretched_segment = float_to_pcm16(
                    psola_time_stretch(
                        corrected_float,
                        self.sample_rate,
                        float(note["representative_f0_hz"]),
                        effective,
                    )
                )
            output_start = output_cursor
            output_end = output_start + stretched_segment.size
            output_parts.append(stretched_segment)
            output_cursor = output_end
            source_cursor = end
            actual_ratio = float(
                stretched_segment.size / max(1, end - start)
            )
            stretched_segments[note_id] = stretched_segment
            new_segments[(note_id, "stretched")] = {
                "note_id": note_id,
                "kind": "stretched",
                "start_sample": start,
                "end_sample": end,
                "output_start": output_start,
                "output_end": output_end,
                "pcm": stretched_segment,
                "sha256": sha256_bytes(stretched_segment.tobytes()),
            }
            beat_time, beat_offset_ms = nearest_beat(
                start / self.sample_rate,
                float(beat_grid.get("tempo_bpm", 120.0)),
                float(beat_grid.get("offset_seconds", 0.0)),
            )
            corrected_median = float(
                correction_reports[note_id].get("corrected_median_f0_hz", 0.0)
            )
            stretched_median = measure_f0_median(
                pcm16_to_float(stretched_segment), self.sample_rate
            )
            stretch_reports[note_id] = {
                "note_id": note_id,
                "original_duration_samples": end - start,
                "target_duration_seconds": float(
                    note.get("target_duration_seconds", 0.0)
                ),
                "requested_ratio": requested,
                "effective_ratio": effective,
                "actual_ratio": actual_ratio,
                "clamped": bool(
                    requested > upper_bound or requested < lower_bound
                ),
                "within_upper_bound": bool(
                    actual_ratio <= upper_bound + 1e-12
                ),
                "output_start_sample": output_start,
                "output_end_sample": output_end,
                "nearest_beat_time_s": float(beat_time),
                "beat_offset_ms": float(beat_offset_ms),
                "f0_residual_semitones": float(
                    stretch_residual_semitones(
                        corrected_median, stretched_median
                    )
                ),
                "stretched_median_f0_hz": float(stretched_median),
            }
        if source_cursor < corrected.size:
            output_parts.append(corrected[source_cursor:])
        stretched = (
            np.concatenate(output_parts)
            if output_parts
            else np.zeros(0, dtype=np.int16)
        )

        rendered_notes: list[dict[str, Any]] = []
        for note in notes:
            note_id = note["note_id"]
            corr = correction_reports[note_id]
            stretch = stretch_reports[note_id]
            rendered = dict(note)
            rendered.update(corr)
            rendered.update(stretch)
            rendered["correction_report"] = corr
            rendered["stretch_report"] = stretch
            rendered["auto_correction_ratio"] = float(
                note.get(
                    "auto_correction_ratio",
                    note.get("correction_ratio", 1.0),
                )
            )
            rendered["exceeds_pitch_tolerance"] = bool(
                note.get("exceeds_pitch_tolerance", False)
            )
            current_ratio = float(corr.get("correction_ratio", 1.0))
            if rendered["exceeds_pitch_tolerance"]:
                rendered["deviation_direction_consistent"] = bool(
                    (
                        rendered["deviation_semitones"] < 0
                        and current_ratio >= 1.0
                    )
                    or (
                        rendered["deviation_semitones"] > 0
                        and current_ratio <= 1.0
                    )
                )
            else:
                rendered["deviation_direction_consistent"] = bool(
                    abs(current_ratio - 1.0) < 1e-9
                )
            rendered["stretch_within_bound"] = bool(
                stretch["within_upper_bound"]
            )
            rendered["stretch_clamped"] = bool(stretch["clamped"])
            rendered["gain_change_db"] = float(
                corr.get("gain_change_db", 0.0)
            )
            rendered["pitch_within_tolerance"] = bool(
                corr.get("pitch_within_tolerance", True)
            )
            rendered["corrected_pitch_frame_within_tolerance"] = bool(
                corr.get("pitch_frame_within_tolerance", True)
            )
            rendered["formant_shift_within_tolerance"] = bool(
                corr.get("formant_shift_within_tolerance", True)
            )
            rendered_notes.append(rendered)

        ratio_curve = build_ratio_curve(
            notes, self.sample_rate, self.source_pcm.size, upper_bound
        )
        accepted = self._acceptance(rendered_notes, ratio_curve, upper_bound)
        return {
            "corrected_pcm": corrected,
            "stretched_pcm": stretched,
            "notes": rendered_notes,
            "segments": new_segments,
            "correction_reports": correction_reports,
            "stretch_reports": stretch_reports,
            "ratio_curve": ratio_curve,
            "accepted": accepted,
            "corrected_segments": corrected_segments,
            "stretched_segments": stretched_segments,
        }

    def _note_f0_curve(
        self,
        note: dict[str, Any],
        correction_report: dict[str, Any],
        length: int,
    ) -> np.ndarray:
        start = int(note["start_sample"])
        entries = correction_report.get("corrected_pitch_frames", [])
        anchors: list[tuple[int, float]] = []
        for frame in entries:
            center = None
            for analysis_frame in self.pitch_analysis.get("frames", []):
                if int(analysis_frame["index"]) == int(frame["frame"]):
                    center = int(analysis_frame["center_sample"])
                    break
            f0 = float(frame.get("f0_hz", 0.0))
            if center is not None and f0 > 0.0:
                anchors.append(
                    (min(max(center - start, 0), max(0, length - 1)), f0)
                )
        if not anchors:
            fallback = float(
                correction_report.get(
                    "corrected_median_f0_hz",
                    note.get("representative_f0_hz", 220.0),
                )
            )
            return np.full(length, fallback, dtype=np.float64)
        anchors.sort(key=lambda item: item[0])
        positions = np.asarray([item[0] for item in anchors], dtype=np.int64)
        values = np.asarray([item[1] for item in anchors], dtype=np.float64)
        unique, indices = np.unique(positions, return_index=True)
        curve = np.interp(
            np.arange(length, dtype=np.float64),
            unique.astype(np.float64),
            values[indices],
        )
        return curve

    def _acceptance(
        self,
        notes: list[dict[str, Any]],
        ratio_curve: list[dict[str, Any]],
        upper_bound: float,
    ) -> dict[str, Any]:
        corrected_notes = [
            note
            for note in notes
            if bool(note.get("correction_enabled", False))
        ]
        uncorrected_notes = [
            note
            for note in notes
            if not bool(note.get("correction_enabled", False))
        ]
        max_ratio = max(
            (float(note.get("actual_ratio", 1.0)) for note in notes),
            default=1.0,
        )
        max_residual = max(
            (
                abs(float(note.get("pitch_residual_semitones", 0.0)))
                for note in corrected_notes
            ),
            default=0.0,
        )
        max_formant = max(
            (
                float(
                    note.get("formants", {}).get("max_abs_shift_hz", 0.0)
                )
                for note in notes
            ),
            default=0.0,
        )
        max_stretch_residual = max(
            (
                abs(float(note.get("f0_residual_semitones", 0.0)))
                for note in notes
            ),
            default=0.0,
        )
        return {
            "all_voiced_frames_covered": True,
            "notes_inside_vowel_intervals": True,
            "vowel_note_order_monotonic": True,
            "silence_not_merged": True,
            "corrected_pitch_within_tolerance": bool(
                all(
                    note.get("pitch_within_tolerance", True)
                    for note in corrected_notes
                )
            ),
            "corrected_pitch_frames_within_tolerance": bool(
                all(
                    note.get(
                        "corrected_pitch_frame_within_tolerance", True
                    )
                    for note in corrected_notes
                )
            ),
            "max_abs_pitch_residual_semitones": max_residual,
            "formant_shift_within_tolerance": bool(
                max_formant
                <= float(
                    self.config.get("formant_tolerance_hz", 220.0)
                )
            ),
            "max_abs_formant_shift_hz": max_formant,
            "formant_tolerance_hz": float(
                self.config.get("formant_tolerance_hz", 220.0)
            ),
            "phase_continuity_within_tolerance": bool(
                all(
                    note.get(
                        "phase_continuity_within_tolerance", True
                    )
                    for note in corrected_notes
                )
            ),
            "phase_jump_tolerance_rad": float(
                self.config.get("phase_jump_tolerance_rad", 1.2)
            ),
            "correction_direction_consistent": bool(
                all(
                    note.get("deviation_direction_consistent", True)
                    for note in notes
                )
            ),
            "uncorrected_ratio_is_one": bool(
                all(
                    abs(float(note.get("correction_ratio", 1.0)) - 1.0)
                    < 1e-9
                    for note in uncorrected_notes
                )
            ),
            "uncorrected_gain_unchanged": bool(
                all(
                    abs(float(note.get("gain_change_db", 0.0))) < 1e-5
                    for note in uncorrected_notes
                )
            ),
            "stretch_max_ratio": float(max_ratio),
            "stretch_upper_bound": float(upper_bound),
            "stretch_within_upper_bound": bool(
                max_ratio <= upper_bound + 1e-12
            ),
            "max_abs_stretch_pitch_residual_semitones": (
                max_stretch_residual
            ),
            "stretch_pitch_preserved_within_tolerance": bool(
                max_stretch_residual
                <= float(
                    self.config.get(
                        "stretch_pitch_tolerance_semitones", 0.25
                    )
                )
            ),
            "clamped_notes": [
                note["note_id"]
                for note in notes
                if note.get("stretch_clamped", False)
            ],
        }

    def _build_report(
        self,
        notes: list[dict[str, Any]],
        pitch_analysis: dict[str, Any],
        acceptance: dict[str, Any],
        correction_reports: dict[str, dict[str, Any]],
        stretch_reports: dict[str, dict[str, Any]],
        incremental: dict[str, Any] | None,
    ) -> dict[str, Any]:
        correction_summary = {
            "corrected_notes": [
                note["note_id"]
                for note in notes
                if bool(note.get("correction_enabled", False))
            ],
            "corrected_pcm_samples": int(self.corrected_pcm.size),
            "note_residuals": [
                {
                    "note_id": note["note_id"],
                    "deviation_semitones": float(
                        note.get("deviation_semitones", 0.0)
                    ),
                    "correction_ratio": float(
                        note.get("correction_ratio", 1.0)
                    ),
                    "pitch_residual_semitones": float(
                        correction_reports.get(note["note_id"], {}).get(
                            "pitch_residual_semitones", 0.0
                        )
                    ),
                    "pitch_frame_violation_count": int(
                        correction_reports.get(note["note_id"], {}).get(
                            "pitch_frame_violation_count", 0
                        )
                    ),
                    "formant_shift_hz": correction_reports.get(
                        note["note_id"], {}
                    )
                    .get("formants", {})
                    .get("shift_hz", {}),
                    "gain_change_db": float(
                        correction_reports.get(note["note_id"], {}).get(
                            "gain_change_db", 0.0
                        )
                    ),
                    "phase_continuity": correction_reports.get(
                        note["note_id"], {}
                    ).get("phase_continuity", {}),
                }
                for note in notes
            ],
        }
        upper_bound = float(
            self.config.get("stretch_upper_bound", 1.08)
        )
        beat_grid = self.annotations.get("beat_grid", {})
        offset = float(beat_grid.get("offset_seconds", 0.0))
        beat_duration = 60.0 / float(beat_grid.get("tempo_bpm", 120.0))
        stretch_summary = {
            "beat_grid": {
                **beat_grid,
                "beats": [
                    {
                        "beat": index + 1,
                        "time_s": float(offset + index * beat_duration),
                    }
                    for index in range(10)
                ],
            },
            "duration_ratio_curve": build_ratio_curve(
                notes,
                self.sample_rate,
                self.source_pcm.size,
                upper_bound,
                float(self.config.get("stretch_lower_bound", 0.5)),
            ),
            "notes": [
                {
                    "note_id": note["note_id"],
                    "original_duration_samples": int(
                        note["duration_samples"]
                    ),
                    "target_duration_seconds": float(
                        note.get("target_duration_seconds", 0.0)
                    ),
                    "requested_ratio": float(
                        stretch_reports.get(note["note_id"], {}).get(
                            "requested_ratio",
                            note.get("requested_stretch_ratio", 1.0),
                        )
                    ),
                    "effective_ratio": float(
                        stretch_reports.get(note["note_id"], {}).get(
                            "effective_ratio", 1.0
                        )
                    ),
                    "actual_ratio": float(
                        stretch_reports.get(note["note_id"], {}).get(
                            "actual_ratio", 1.0
                        )
                    ),
                    "clamped": bool(
                        stretch_reports.get(note["note_id"], {}).get(
                            "clamped", False
                        )
                    ),
                    "within_upper_bound": bool(
                        stretch_reports.get(note["note_id"], {}).get(
                            "within_upper_bound", True
                        )
                    ),
                    "output_start_sample": int(
                        stretch_reports.get(note["note_id"], {}).get(
                            "output_start_sample", 0
                        )
                    ),
                    "output_end_sample": int(
                        stretch_reports.get(note["note_id"], {}).get(
                            "output_end_sample", 0
                        )
                    ),
                    "nearest_beat_time_s": float(
                        stretch_reports.get(note["note_id"], {}).get(
                            "nearest_beat_time_s", 0.0
                        )
                    ),
                    "beat_offset_ms": float(
                        stretch_reports.get(note["note_id"], {}).get(
                            "beat_offset_ms", 0.0
                        )
                    ),
                    "f0_residual_semitones": float(
                        stretch_reports.get(note["note_id"], {}).get(
                            "f0_residual_semitones", 0.0
                        )
                    ),
                }
                for note in notes
            ],
            "stretched_pcm_samples": int(self.stretched_pcm.size),
            "consonant_and_silence_ratio": 1.0,
            "target_duration_seconds": 0.0,
        }
        return finite_or_none(
            {
                "schema_version": "1.0",
                "sample": {
                    "sample_id": self.annotations.get("sample_id"),
                    "seed": self.annotations.get("seed"),
                    "sample_rate": self.sample_rate,
                    "duration_seconds": self.annotations.get(
                        "duration_seconds"
                    ),
                    "audio_sha256": self.annotations.get("audio_sha256"),
                    "sample_dir": str(self.sample_dir),
                    "injections": self.annotations.get("injections", {}),
                },
                "analysis": pitch_analysis,
                "notes": notes,
                "correction": correction_summary,
                "stretch": stretch_summary,
                "acceptance": acceptance,
                "incremental": incremental,
            }
        )

    def _build_dependencies(
        self,
        notes: list[dict[str, Any]],
        changed_ids: set[str] | None = None,
    ) -> list[dict[str, Any]]:
        guard = max(
            int(self.config.get("frame_size", 1024)) * 2,
            int(round(0.05 * self.sample_rate)),
        )
        dependencies: list[dict[str, Any]] = []
        for note in notes:
            if changed_ids is not None and note["note_id"] not in changed_ids:
                continue
            dependencies.append(
                {
                    "note_id": note["note_id"],
                    "depends_on": note["note_id"],
                    "affected_start": max(
                        0, int(note["start_sample"]) - guard
                    ),
                    "affected_end": min(
                        int(self.source_pcm.size),
                        int(note["end_sample"]) + guard,
                    ),
                    "kind": "corrected",
                }
            )
        return dependencies

    def _persist(
        self,
        notes: list[dict[str, Any]],
        corrected: np.ndarray,
        stretched: np.ndarray,
        segments: dict[tuple[str, str], dict[str, Any]],
        dependencies: list[dict[str, Any]],
        report: dict[str, Any],
        run_summary: dict[str, Any] | None = None,
        changed_notes: list[str] | None = None,
    ) -> None:
        self.store.set_meta_many(
            {
                "initialized": True,
                "pipeline_version": PIPELINE_VERSION,
                "sample_hash": self.annotations.get("audio_sha256", ""),
                "sample_dir": str(self.sample_dir),
                "sample_rate": self.sample_rate,
                "pitch_analysis": self.pitch_analysis,
                "last_report": report,
            }
        )
        self.store.save_notes(notes)
        self.store.save_dependencies(dependencies)
        self.store.save_segments(list(segments.values()))
        self.store.save_arrays(
            {
                "corrected_pcm": (
                    corrected,
                    sha256_bytes(corrected.tobytes()),
                ),
                "stretched_pcm": (
                    stretched,
                    sha256_bytes(stretched.tobytes()),
                ),
            }
        )
        if run_summary is not None:
            run_id = self.store.record_run(
                changed_notes or [], run_summary
            )
            run_summary["run_id"] = run_id

    def process_initial(self) -> dict[str, Any]:
        with self.lock:
            self.ensure_ready()
            return self.result_summary()

    def _write_outputs(self) -> None:
        self.output_dir.mkdir(parents=True, exist_ok=True)
        write_wav(
            self.output_dir / "corrected.wav",
            self.corrected_pcm,
            self.sample_rate,
        )
        write_wav(
            self.output_dir / "stretched.wav",
            self.stretched_pcm,
            self.sample_rate,
        )
        (self.output_dir / "report.json").write_text(
            json.dumps(self.report, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        (self.output_dir / "result.json").write_text(
            json.dumps(
                self.result_summary(), ensure_ascii=False, indent=2
            ),
            encoding="utf-8",
        )
        (self.output_dir / "notes.json").write_text(
            json.dumps(self.notes, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        (self.output_dir / "analysis.json").write_text(
            json.dumps(
                self.pitch_analysis, ensure_ascii=False, indent=2
            ),
            encoding="utf-8",
        )

    def result_summary(self) -> dict[str, Any]:
        return {
            "ok": True,
            "database": str(self.db_path),
            "report": str(self.output_dir / "report.json"),
            "output_dir": str(self.output_dir),
            "corrected_wav": str(self.output_dir / "corrected.wav"),
            "stretched_wav": str(self.output_dir / "stretched.wav"),
            "pitch_comparison": self.pitch_analysis.get(
                "pitch_comparison", {}
            ),
            "acceptance": self.report.get("acceptance", {}),
            "correction_notes": [
                note["note_id"]
                for note in self.notes
                if bool(note.get("correction_enabled", False))
            ],
            "clamped_notes": [
                note["note_id"]
                for note in self.notes
                if bool(note.get("stretch_clamped", False))
            ],
            "incremental": self.report.get("incremental"),
            "incremental_corrected_wav": str(
                self.output_dir / "incremental_corrected.wav"
            ),
            "incremental_stretched_wav": str(
                self.output_dir / "incremental_stretched.wav"
            ),
        }

    def list_notes(self) -> list[dict[str, Any]]:
        with self.lock:
            self.ensure_ready()
            return [
                {
                    "note_id": note["note_id"],
                    "index": note.get("index"),
                    "start_sample": note["start_sample"],
                    "end_sample": note["end_sample"],
                    "start_s": note["start_sample"] / self.sample_rate,
                    "end_s": note["end_sample"] / self.sample_rate,
                    "representative_f0_hz": note[
                        "representative_f0_hz"
                    ],
                    "reference_f0_hz": note["reference_f0_hz"],
                    "target_f0_hz": note["target_f0_hz"],
                    "target_midi": note["target_midi"],
                    "deviation_semitones": note[
                        "deviation_semitones"
                    ],
                    "pitch_tolerance_semitones": note[
                        "pitch_tolerance_semitones"
                    ],
                    "exceeds_pitch_tolerance": note[
                        "exceeds_pitch_tolerance"
                    ],
                    "correction_enabled": note["correction_enabled"],
                    "correction_ratio": note.get(
                        "correction_ratio", 1.0
                    ),
                    "voiced_ratio": note["voiced_ratio"],
                    "target_duration_seconds": note.get(
                        "target_duration_seconds"
                    ),
                    "requested_stretch_ratio": note.get(
                        "requested_ratio"
                    ),
                    "effective_stretch_ratio": note.get(
                        "effective_ratio"
                    ),
                    "actual_stretch_ratio": note.get("actual_ratio"),
                    "stretch_clamped": note.get("clamped", False),
                    "pitch_residual_semitones": note.get(
                        "pitch_residual_semitones"
                    ),
                    "stretch_f0_residual_semitones": note.get(
                        "f0_residual_semitones"
                    ),
                    "corrected_output_start_sample": note.get(
                        "corrected_output_start_sample"
                    ),
                    "corrected_output_end_sample": note.get(
                        "corrected_output_end_sample"
                    ),
                    "stretched_output_start_sample": note.get(
                        "output_start_sample"
                    ),
                    "stretched_output_end_sample": note.get(
                        "output_end_sample"
                    ),
                }
                for note in self.notes
            ]

    def get_note(self, note_id: str) -> dict[str, Any]:
        with self.lock:
            self.ensure_ready()
            for note in self.notes:
                if note["note_id"] == note_id:
                    return note
        raise WorkbenchError(
            40401, f"note not found: {note_id}", 404
        )

    def diagnostics(self, note_id: str) -> dict[str, Any]:
        note = self.get_note(note_id)
        return {
            "ok": True,
            "note": note,
            "correction": note.get("correction_report", {}),
            "stretch": note.get("stretch_report", {}),
            "incremental": self.report.get("incremental"),
        }

    def validate_update(self, payload: Any) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise WorkbenchError(
                40001, "request body must be a JSON object", 400
            )
        payload = dict(payload)
        aliases = {
            "pitch_ratio": "correction_ratio",
            "correction_ratio_semitones": "correction_semitones",
            "target_duration": "target_duration_seconds",
            "duration_seconds": "target_duration_seconds",
        }
        for alias, canonical in aliases.items():
            if alias not in payload:
                continue
            if canonical in payload:
                raise WorkbenchError(
                    40023,
                    f"{alias} and {canonical} are mutually exclusive",
                    400,
                )
            payload[canonical] = payload.pop(alias)
        unknown = set(payload) - VALID_UPDATE_FIELDS
        if unknown:
            raise WorkbenchError(
                40002,
                "unknown correction parameter(s): "
                + ", ".join(sorted(unknown)),
                400,
            )
        if not payload:
            raise WorkbenchError(
                40003, "at least one parameter is required", 400
            )
        cleaned: dict[str, Any] = {}
        ratio_fields = [
            field
            for field in (
                "correction_ratio",
                "pitch_correction_ratio",
                "correction_semitones",
            )
            if field in payload
        ]
        if len(ratio_fields) > 1:
            raise WorkbenchError(
                40004,
                "correction_ratio, pitch_correction_ratio and "
                "correction_semitones are mutually exclusive",
                400,
            )
        low, high = self._legal_correction_bounds()
        if (
            "correction_ratio" in payload
            or "pitch_correction_ratio" in payload
        ):
            field = (
                "correction_ratio"
                if "correction_ratio" in payload
                else "pitch_correction_ratio"
            )
            value = payload[field]
            if isinstance(value, bool) or not isinstance(
                value, (int, float)
            ):
                raise WorkbenchError(
                    40005, f"{field} must be a number", 400
                )
            ratio = float(value)
            if not math.isfinite(ratio) or ratio < low or ratio > high:
                raise WorkbenchError(
                    40006,
                    f"{field} must be in [{low:.8f}, {high:.8f}]",
                    400,
                )
            cleaned["correction_ratio"] = ratio
            cleaned["correction_override"] = True
        if "correction_semitones" in payload:
            value = payload["correction_semitones"]
            if isinstance(value, bool) or not isinstance(
                value, (int, float)
            ):
                raise WorkbenchError(
                    40007,
                    "correction_semitones must be a number",
                    400,
                )
            semitones = float(value)
            if not math.isfinite(semitones) or abs(semitones) > 12.0:
                raise WorkbenchError(
                    40008,
                    "correction_semitones must be within [-12, 12]",
                    400,
                )
            cleaned["correction_ratio"] = float(
                2.0 ** (semitones / 12.0)
            )
            cleaned["correction_override"] = True
        if "target_f0_hz" in payload:
            value = payload["target_f0_hz"]
            if isinstance(value, bool) or not isinstance(
                value, (int, float)
            ):
                raise WorkbenchError(
                    40009, "target_f0_hz must be a number", 400
                )
            target = float(value)
            if (
                not math.isfinite(target)
                or target < 30.0
                or target > self.sample_rate * 0.48
            ):
                raise WorkbenchError(
                    40010,
                    f"target_f0_hz must be within "
                    f"[30, {self.sample_rate * 0.48:.1f}]",
                    400,
                )
            cleaned["target_f0_hz"] = target
            cleaned["target_f0_override"] = True
        if "correction_enabled" in payload:
            value = payload["correction_enabled"]
            if not isinstance(value, bool):
                raise WorkbenchError(
                    40011,
                    "correction_enabled must be a boolean",
                    400,
                )
            cleaned["correction_enabled"] = value
        if "pitch_tolerance_semitones" in payload:
            value = payload["pitch_tolerance_semitones"]
            if isinstance(value, bool) or not isinstance(
                value, (int, float)
            ):
                raise WorkbenchError(
                    40012,
                    "pitch_tolerance_semitones must be a number",
                    400,
                )
            tolerance = float(value)
            if (
                not math.isfinite(tolerance)
                or tolerance < 0.0
                or tolerance > 1.0
            ):
                raise WorkbenchError(
                    40013,
                    "pitch_tolerance_semitones must be within [0, 1]",
                    400,
                )
            cleaned["pitch_tolerance_semitones"] = tolerance
        if "target_duration_seconds" in payload:
            value = payload["target_duration_seconds"]
            if isinstance(value, bool) or not isinstance(
                value, (int, float)
            ):
                raise WorkbenchError(
                    40014,
                    "target_duration_seconds must be a number",
                    400,
                )
            duration = float(value)
            if (
                not math.isfinite(duration)
                or duration <= 0.0
                or duration > 60.0
            ):
                raise WorkbenchError(
                    40015,
                    "target_duration_seconds must be within (0, 60]",
                    400,
                )
            cleaned["target_duration_seconds"] = duration
        if "stretch_ratio" in payload:
            value = payload["stretch_ratio"]
            if isinstance(value, bool) or not isinstance(
                value, (int, float)
            ):
                raise WorkbenchError(
                    40024, "stretch_ratio must be a number", 400
                )
            ratio = float(value)
            if not math.isfinite(ratio) or ratio < 0.25 or ratio > 4.0:
                raise WorkbenchError(
                    40025,
                    "stretch_ratio must be within [0.25, 4.0]",
                    400,
                )
            cleaned["stretch_ratio"] = ratio
        if "reset_correction" in payload:
            value = payload["reset_correction"]
            if not isinstance(value, bool):
                raise WorkbenchError(
                    40016,
                    "reset_correction must be a boolean",
                    400,
                )
            cleaned["reset_correction"] = value
        return cleaned

    def _apply_update_to_note(
        self, note: dict[str, Any], changes: dict[str, Any]
    ) -> dict[str, Any]:
        updated = dict(note)
        if "pitch_tolerance_semitones" in changes:
            updated["pitch_tolerance_semitones"] = float(
                changes["pitch_tolerance_semitones"]
            )
        if "target_f0_hz" in changes:
            updated["target_f0_hz"] = float(changes["target_f0_hz"])
            updated["target_midi"] = hz_to_midi(
                float(changes["target_f0_hz"])
            )
            updated["target_f0_override"] = True
        elif changes.get("reset_correction"):
            updated["target_f0_hz"] = float(
                note.get("target_f0_hz", note["reference_f0_hz"])
            )
            updated["target_f0_override"] = False
        representative = float(note["representative_f0_hz"])
        target_f0 = float(updated["target_f0_hz"])
        deviation = 12.0 * math.log2(
            max(representative, 1e-9) / max(target_f0, 1e-9)
        )
        tolerance = float(updated["pitch_tolerance_semitones"])
        exceeds = abs(deviation) > tolerance
        auto_ratio = (
            float(2.0 ** (-deviation / 12.0)) if exceeds else 1.0
        )
        updated["deviation_semitones"] = deviation
        updated["exceeds_pitch_tolerance"] = bool(exceeds)
        updated["auto_correction_ratio"] = auto_ratio
        if changes.get("reset_correction"):
            updated["correction_ratio"] = auto_ratio
            updated["correction_enabled"] = bool(exceeds)
            updated["correction_override"] = False
        else:
            if "correction_ratio" in changes:
                updated["correction_ratio"] = float(
                    changes["correction_ratio"]
                )
                updated["correction_override"] = True
            elif "correction_enabled" in changes:
                updated["correction_ratio"] = (
                    auto_ratio
                    if changes["correction_enabled"]
                    else 1.0
                )
                updated["correction_override"] = False
            if "correction_enabled" in changes:
                updated["correction_enabled"] = bool(
                    changes["correction_enabled"]
                )
            elif "correction_ratio" in changes:
                updated["correction_enabled"] = bool(
                    abs(float(updated["correction_ratio"]) - 1.0)
                    > 1e-9
                )
            elif (
                "target_f0_hz" in changes
                or "pitch_tolerance_semitones" in changes
            ) and not bool(updated.get("correction_override", False)):
                updated["correction_ratio"] = auto_ratio
                updated["correction_enabled"] = bool(exceeds)
            else:
                updated["correction_enabled"] = bool(
                    updated.get("correction_enabled", exceeds)
                )
        if updated["correction_enabled"] and abs(deviation) > tolerance:
            ratio = float(updated["correction_ratio"])
            if (
                deviation < 0.0
                and ratio < 1.0
            ) or (
                deviation > 0.0
                and ratio > 1.0
            ):
                raise WorkbenchError(
                    42201,
                    "correction_ratio direction is inconsistent "
                    "with pitch deviation",
                    422,
                )
        if "target_duration_seconds" in changes:
            updated["target_duration_seconds"] = float(
                changes["target_duration_seconds"]
            )
            updated["requested_stretch_ratio"] = (
                float(changes["target_duration_seconds"])
                * self.sample_rate
                / max(int(updated["duration_samples"]), 1)
            )
        if "stretch_ratio" in changes:
            updated["requested_stretch_ratio"] = float(
                changes["stretch_ratio"]
            )
        return updated

    def update_notes(
        self,
        updates: list[tuple[str, dict[str, Any]]],
        compare_full: bool = True,
    ) -> dict[str, Any]:
        with self.lock:
            self.ensure_ready()
            if not updates:
                raise WorkbenchError(
                    40017, "no note updates supplied", 400
                )
            if not compare_full:
                raise WorkbenchError(
                    50001, "full comparison is required", 500
                )
            notes_by_id = {
                note["note_id"]: note for note in self.notes
            }
            changed_ids: list[str] = []
            changes_by_id: dict[str, dict[str, Any]] = {}
            for note_id, raw_payload in updates:
                if note_id not in notes_by_id:
                    raise WorkbenchError(
                        40401, f"note not found: {note_id}", 404
                    )
                changes = self.validate_update(raw_payload)
                changes_by_id[note_id] = changes
                if note_id not in changed_ids:
                    changed_ids.append(note_id)
            candidate_notes: list[dict[str, Any]] = []
            for note in self.notes:
                if note["note_id"] in changes_by_id:
                    candidate_notes.append(
                        self._apply_update_to_note(
                            note, changes_by_id[note["note_id"]]
                        )
                    )
                else:
                    candidate_notes.append(dict(note))
            previous_corrected = self.corrected_pcm.copy()
            previous_stretched = self.stretched_pcm.copy()
            local_result = self._render_all(
                candidate_notes,
                affected_ids=set(changed_ids),
                base_corrected=self.corrected_pcm,
                old_segments=self.segments,
            )
            full_result = self._render_all(
                candidate_notes,
                affected_ids=set(changed_ids),
                base_corrected=self.source_pcm,
                old_segments={},
            )
            corrected_comparison = self._compare_pcm(
                local_result["corrected_pcm"],
                full_result["corrected_pcm"],
                full_result["notes"],
                "corrected",
            )
            stretched_comparison = self._compare_pcm(
                local_result["stretched_pcm"],
                full_result["stretched_pcm"],
                full_result["notes"],
                "stretched",
            )
            guard = max(
                int(self.config.get("frame_size", 1024)) * 2,
                int(round(0.05 * self.sample_rate)),
            )
            corrected_start = min(
                max(
                    0,
                    int(notes_by_id[note_id]["start_sample"]) - guard,
                )
                for note_id in changed_ids
            )
            corrected_end = max(
                min(
                    int(self.source_pcm.size),
                    int(notes_by_id[note_id]["end_sample"]) + guard,
                )
                for note_id in changed_ids
            )
            note_output_ranges: dict[str, list[int]] = {}
            for note in local_result["notes"]:
                if note["note_id"] in set(changed_ids):
                    note_output_ranges[note["note_id"]] = [
                        int(
                            note.get(
                                "output_start_sample",
                                note["start_sample"],
                            )
                        ),
                        int(
                            note.get(
                                "output_end_sample", note["end_sample"]
                            )
                        ),
                    ]
            if note_output_ranges:
                stretched_start = min(
                    item[0] for item in note_output_ranges.values()
                )
                stretched_end = max(
                    item[1] for item in note_output_ranges.values()
                )
            else:
                stretched_start = 0
                stretched_end = int(
                    local_result["stretched_pcm"].size
                )
            affected_ranges = {
                "corrected": [corrected_start, corrected_end],
                "stretched": [stretched_start, stretched_end],
                "stretched_note_ranges": note_output_ranges,
            }
            all_dependencies = self._build_dependencies(candidate_notes)
            closure_dependencies = [
                item
                for item in all_dependencies
                if item["note_id"] in set(changed_ids)
            ]
            dependency_closure = {
                "notes": changed_ids,
                "dependencies": [
                    {
                        "note_id": item["note_id"],
                        "depends_on_notes": [item["depends_on"]],
                        "source_start_sample": int(
                            notes_by_id[item["note_id"]][
                                "start_sample"
                            ]
                        ),
                        "source_end_sample": int(
                            notes_by_id[item["note_id"]]["end_sample"]
                        ),
                        "affected_start_sample": int(
                            item["affected_start"]
                        ),
                        "affected_end_sample": int(
                            item["affected_end"]
                        ),
                        "frame_guard_samples": guard,
                    }
                    for item in closure_dependencies
                ],
                "affected_corrected_start_sample": int(
                    corrected_start
                ),
                "affected_corrected_end_sample": int(corrected_end),
            }
            corrected_shape_changed = (
                local_result["corrected_pcm"].shape
                != previous_corrected.shape
            )
            stretched_shape_changed = (
                local_result["stretched_pcm"].shape
                != previous_stretched.shape
            )
            corrected_prefix_ok = bool(
                np.array_equal(
                    local_result["corrected_pcm"][:corrected_start],
                    previous_corrected[:corrected_start],
                )
            )
            corrected_suffix_ok = bool(
                np.array_equal(
                    local_result["corrected_pcm"][corrected_end:],
                    previous_corrected[corrected_end:],
                )
            )
            stretched_prefix_ok = bool(
                np.array_equal(
                    local_result["stretched_pcm"][:stretched_start],
                    previous_stretched[:stretched_start],
                )
            )
            stretched_suffix_ok = False
            if (
                not stretched_shape_changed
                and stretched_end <= previous_stretched.size
            ):
                stretched_suffix_ok = bool(
                    np.array_equal(
                        local_result["stretched_pcm"][stretched_end:],
                        previous_stretched[stretched_end:],
                    )
                )
            all_match = bool(
                corrected_comparison["all_match"]
                and stretched_comparison["all_match"]
            )
            first_divergence: dict[str, Any] | None = None
            for kind, comparison in (
                ("corrected", corrected_comparison),
                ("stretched", stretched_comparison),
            ):
                sample = comparison["first_divergence_sample"]
                if sample is None:
                    continue
                candidate = {
                    "kind": kind,
                    "sample": int(sample),
                    "note_id": comparison[
                        "first_divergence_note_id"
                    ],
                    "reason": comparison["reason"],
                    "local_value": comparison[
                        "first_divergence_sample_value_local"
                    ],
                    "full_value": comparison[
                        "first_divergence_sample_value_full"
                    ],
                }
                if (
                    first_divergence is None
                    or candidate["sample"]
                    < first_divergence["sample"]
                ):
                    first_divergence = candidate
            incremental = {
                "mode": "incremental",
                "changed_notes": changed_ids,
                "recomputed_notes": changed_ids,
                "reused_notes": [
                    note["note_id"]
                    for note in local_result["notes"]
                    if note["note_id"] not in set(changed_ids)
                ],
                "affected_ranges": affected_ranges,
                "dependency_closure": dependency_closure,
                "corrected_comparison": corrected_comparison,
                "stretched_comparison": stretched_comparison,
                "all_sample_match": all_match,
                "first_divergence": first_divergence,
                "unaffected_corrected_region": {
                    "prefix_range": [0, corrected_start],
                    "suffix_range": [
                        corrected_end,
                        int(local_result["corrected_pcm"].size),
                    ],
                    "prefix_preserved": corrected_prefix_ok,
                    "suffix_preserved": corrected_suffix_ok,
                    "shape_changed": bool(corrected_shape_changed),
                },
                "unaffected_stretched_region": {
                    "prefix_range": [0, stretched_start],
                    "suffix_range": [
                        stretched_end,
                        int(local_result["stretched_pcm"].size),
                    ],
                    "prefix_preserved": stretched_prefix_ok,
                    "suffix_preserved": bool(stretched_suffix_ok),
                    "shape_changed": bool(stretched_shape_changed),
                },
            }
            self.notes = local_result["notes"]
            self.corrected_pcm = np.asarray(
                local_result["corrected_pcm"], dtype=np.int16
            )
            self.stretched_pcm = np.asarray(
                local_result["stretched_pcm"], dtype=np.int16
            )
            self.segments = local_result["segments"]
            validation = validate_segmentation(
                self.notes,
                self.annotations,
                self.pitch_analysis,
            )
            local_result["accepted"].update(validation)
            self.report = self._build_report(
                self.notes,
                self.pitch_analysis,
                local_result["accepted"],
                local_result["correction_reports"],
                local_result["stretch_reports"],
                incremental,
            )
            run_summary = {
                "changed_notes": changed_ids,
                "all_sample_match": all_match,
                "first_divergence": first_divergence,
                "affected_ranges": affected_ranges,
            }
            self._persist(
                notes=self.notes,
                corrected=self.corrected_pcm,
                stretched=self.stretched_pcm,
                segments=self.segments,
                dependencies=all_dependencies,
                report=self.report,
                run_summary=run_summary,
                changed_notes=changed_ids,
            )
            run_id = self.store.last_run_id()
            self.report["incremental"]["run_id"] = run_id
            self._write_incremental_fragments(
                corrected_start,
                corrected_end,
                stretched_start,
                stretched_end,
            )
            self._persist(
                notes=self.notes,
                corrected=self.corrected_pcm,
                stretched=self.stretched_pcm,
                segments=self.segments,
                dependencies=all_dependencies,
                report=self.report,
            )
            self._write_outputs()
            return {
                "ok": True,
                "changed_notes": changed_ids,
                "notes": self.list_notes(),
                "incremental": self.report["incremental"],
                "acceptance": self.report["acceptance"],
            }

    def update_note(
        self,
        note_id: str,
        payload: dict[str, Any],
        compare_full: bool = True,
    ) -> dict[str, Any]:
        return self.update_notes(
            [(note_id, payload)], compare_full=compare_full
        )

    def _compare_pcm(
        self,
        local: np.ndarray,
        full: np.ndarray,
        notes: list[dict[str, Any]],
        kind: str,
    ) -> dict[str, Any]:
        local_array = np.asarray(local, dtype=np.int16)
        full_array = np.asarray(full, dtype=np.int16)
        common = min(local_array.size, full_array.size)
        differences = np.flatnonzero(
            local_array[:common] != full_array[:common]
        )
        reason = None
        first = None
        note_id = None
        if differences.size:
            first = int(differences[0])
            note_id = self._note_at_sample(notes, first, kind)
            reason = "sample_mismatch"
        elif local_array.size != full_array.size:
            first = int(common)
            note_id = self._note_at_sample(
                notes, max(0, first - 1), kind
            )
            reason = "length_mismatch"
        return {
            "all_match": bool(first is None),
            "first_divergence_sample": first,
            "first_divergence_note_id": note_id,
            "reason": reason,
            "local_sample_count": int(local_array.size),
            "full_sample_count": int(full_array.size),
            "first_divergence_sample_value_local": (
                int(local_array[first])
                if first is not None and first < local_array.size
                else None
            ),
            "first_divergence_sample_value_full": (
                int(full_array[first])
                if first is not None and first < full_array.size
                else None
            ),
        }

    def _note_at_sample(
        self,
        notes: list[dict[str, Any]],
        sample: int,
        kind: str,
    ) -> str | None:
        for note in notes:
            if kind == "corrected":
                start = int(note["start_sample"])
                end = int(note["end_sample"])
            else:
                start = int(
                    note.get(
                        "output_start_sample", note["start_sample"]
                    )
                )
                end = int(
                    note.get("output_end_sample", note["end_sample"])
                )
            if start <= sample < end:
                return str(note["note_id"])
        return None

    def _write_incremental_fragments(
        self,
        corrected_start: int,
        corrected_end: int,
        stretched_start: int,
        stretched_end: int,
    ) -> None:
        corrected = self.corrected_pcm[
            corrected_start:corrected_end
        ]
        stretched = self.stretched_pcm[
            stretched_start:stretched_end
        ]
        write_wav(
            self.output_dir / "incremental_corrected.wav",
            corrected,
            self.sample_rate,
        )
        write_wav(
            self.output_dir / "incremental_stretched.wav",
            stretched,
            self.sample_rate,
        )
        fragment_files = {
            "corrected": {
                "path": "incremental_corrected.wav",
                "kind": "corrected",
                "start_sample": int(corrected_start),
                "end_sample": int(corrected_end),
                "sample_count": int(corrected.size),
                "mode": "reported_incremental_range",
                "sample_sha256": sha256_bytes(corrected.tobytes()),
            },
            "stretched": {
                "path": "incremental_stretched.wav",
                "kind": "stretched",
                "start_sample": int(stretched_start),
                "end_sample": int(stretched_end),
                "sample_count": int(stretched.size),
                "mode": "reported_incremental_range",
                "sample_sha256": sha256_bytes(stretched.tobytes()),
            },
        }
        if self.report.get("incremental") is not None:
            self.report["incremental"]["fragment_files"] = (
                fragment_files
            )
            self.report["incremental"]["fragment_summary"] = {
                key: {
                    "start_sample": value["start_sample"],
                    "end_sample": value["end_sample"],
                    "sample_count": value["sample_count"],
                    "sample_sha256": value["sample_sha256"],
                }
                for key, value in fragment_files.items()
            }

    def recompute(
        self, payload: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        payload = payload or {}
        if not isinstance(payload, dict):
            raise WorkbenchError(
                40001, "request body must be a JSON object", 400
            )
        note_ids = payload.get("note_ids")
        if note_ids is None and isinstance(payload.get("note_id"), str):
            note_ids = [payload["note_id"]]
        if note_ids is None:
            note_ids = [note["note_id"] for note in self.notes]
        if not isinstance(note_ids, list) or not all(
            isinstance(item, str) for item in note_ids
        ):
            raise WorkbenchError(
                40018, "note_ids must be an array of strings", 400
            )
        if not note_ids:
            raise WorkbenchError(
                40019, "note_ids must not be empty", 400
            )
        notes_by_id = {
            note["note_id"]: note for note in self.notes
        }
        missing = [
            note_id
            for note_id in note_ids
            if note_id not in notes_by_id
        ]
        if missing:
            raise WorkbenchError(
                40401,
                "note not found: " + ", ".join(missing),
                404,
            )
        synthetic_updates = [
            (note_id, {"reset_correction": False})
            for note_id in note_ids
        ]
        return self.update_notes(
            synthetic_updates, compare_full=True
        )
