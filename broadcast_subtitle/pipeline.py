from __future__ import annotations

import dataclasses
import json
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from .diagnostics import (
    Anomaly,
    anomaly_counts,
    build_diagnostic_image,
    detect_anomalies,
    diagnostic_record,
    write_diagnostic_index,
    write_json,
)
from .font import FontBook
from .incremental import (
    ChangeApplication,
    ScheduleState,
    apply_change,
    initial_state,
    scheduled_subtitles,
)
from .layout import LayoutResult, layout_subtitle
from .model import Project, Subtitle, format_timecode, save_project
from .render import RenderResult, render_layout


@dataclass
class CueArtifact:
    cue: Subtitle
    layout: LayoutResult
    render: RenderResult
    image_path: str | None
    image_sha256: str
    recomputed: bool = True
    reused_from: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "cue": {
                **self.cue.to_dict(),
                "language": self.cue.language,
                "duration_ms": self.cue.duration_ms,
                "timecode": format_timecode(self.cue.start_ms),
                "end_timecode": format_timecode(self.cue.end_ms),
            },
            "recomputed": self.recomputed,
            "reused_from": self.reused_from,
            "image_path": self.image_path,
            "image_sha256": self.image_sha256,
            "layout": self.layout.to_dict(),
            "render": self.render.to_dict(),
        }


@dataclass
class StateResult:
    state_id: str
    index: int
    state: ScheduleState
    application: ChangeApplication | None
    artifacts: list[CueArtifact]
    anomalies: list[Anomaly]
    diagnostics: list[dict[str, Any]] = field(default_factory=list)
    full_artifacts: list[CueArtifact] = field(default_factory=list)

    def artifact_map(self) -> dict[str, CueArtifact]:
        return {artifact.cue.id: artifact for artifact in self.artifacts}

    def to_dict(self) -> dict[str, Any]:
        return {
            "state_id": self.state_id,
            "index": self.index,
            "schedule": self.state.to_dict(),
            "change": self.application.to_dict() if self.application else None,
            "cue_ids": [artifact.cue.id for artifact in self.artifacts],
            "recomputed_cue_ids": [
                artifact.cue.id for artifact in self.artifacts if artifact.recomputed
            ],
            "reused_cue_ids": [
                artifact.cue.id for artifact in self.artifacts if not artifact.recomputed
            ],
            "anomaly_counts": anomaly_counts(self.anomalies),
            "anomalies": [anomaly.to_dict() for anomaly in self.anomalies],
            "diagnostics": self.diagnostics,
            "artifacts": [artifact.to_dict() for artifact in self.artifacts],
        }


class LayoutEngine:
    def __init__(self) -> None:
        self.font_book = FontBook()

    def layout(
        self, cue: Subtitle, project: Project
    ) -> LayoutResult:
        style = project.styles[cue.style_id]
        return layout_subtitle(
            cue,
            style,
            canvas_size=(project.canvas.width, project.canvas.height),
            font_book=self.font_book,
        )

    def render(
        self,
        layout: LayoutResult,
        output_path: str | Path | None,
    ) -> RenderResult:
        return render_layout(
            layout, output_path=output_path, font_book=self.font_book, draw_guides=False
        )


def build_full_state(
    project: Project,
    state: ScheduleState,
    engine: LayoutEngine,
    image_dir: str | Path | None = None,
    state_id: str = "",
) -> list[CueArtifact]:
    artifacts: list[CueArtifact] = []
    for cue in scheduled_subtitles(project, state):
        layout = engine.layout(cue, project)
        image_path = (
            Path(image_dir) / f"{cue.id}.png" if image_dir is not None else None
        )
        rendered = engine.render(layout, image_path)
        artifacts.append(
            CueArtifact(
                cue=cue,
                layout=layout,
                render=rendered,
                image_path=rendered.image_path,
                image_sha256=rendered.image_sha256,
                recomputed=True,
                reused_from=None,
            )
        )
    return artifacts


def build_incremental_state(
    project: Project,
    state: ScheduleState,
    engine: LayoutEngine,
    previous: list[CueArtifact] | None,
    affected_ids: Iterable[str],
    image_dir: str | Path,
    state_id: str,
    previous_state_id: str | None = None,
) -> list[CueArtifact]:
    affected = set(affected_ids)
    previous_map = {artifact.cue.id: artifact for artifact in previous or []}
    artifacts: list[CueArtifact] = []
    for cue in scheduled_subtitles(project, state):
        can_reuse = (
            cue.id in previous_map
            and cue.id not in affected
            and previous_map[cue.id].cue.start_ms == cue.start_ms
            and previous_map[cue.id].cue.end_ms == cue.end_ms
            and previous_map[cue.id].cue.text == cue.text
            and previous_map[cue.id].cue.style_id == cue.style_id
        )
        if can_reuse:
            prior = previous_map[cue.id]
            artifacts.append(
                dataclasses.replace(
                    prior,
                    cue=cue,
                    recomputed=False,
                    reused_from=previous_state_id,
                )
            )
            continue
        layout = engine.layout(cue, project)
        image_path = Path(image_dir) / f"{cue.id}.png"
        rendered = engine.render(layout, image_path)
        artifacts.append(
            CueArtifact(
                cue=cue,
                layout=layout,
                render=rendered,
                image_path=rendered.image_path,
                image_sha256=rendered.image_sha256,
                recomputed=True,
                reused_from=None,
            )
        )
    return artifacts


def _artifact_render_map(artifact: CueArtifact) -> dict[int, Any]:
    return {
        rendered.layout_glyph.logical_index: rendered
        for rendered in artifact.render.glyphs
    }


def artifact_truth(artifact: CueArtifact) -> dict[str, Any]:
    render_by_index = _artifact_render_map(artifact)
    glyph_sequence = []
    glyph_coordinates = []
    for glyph in artifact.layout.shape.glyphs:
        rendered = render_by_index.get(glyph.logical_index)
        glyph_sequence.append(
            {
                "logical_index": glyph.logical_index,
                "char": glyph.char,
                "shaped_char": glyph.shaped_char,
                "render_char": glyph.render_char,
                "form": glyph.form,
                "joining_type": glyph.joining_type,
                "advance": round(glyph.advance, 4),
                "level": glyph.level,
                "missing": glyph.missing,
            }
        )
        for layout_glyph in artifact.layout.glyphs:
            if layout_glyph.logical_index != glyph.logical_index:
                continue
            glyph_coordinates.append(
                {
                    "logical_index": layout_glyph.logical_index,
                    "line": layout_glyph.line_number,
                    "x": round(layout_glyph.x, 4),
                    "baseline_y": layout_glyph.baseline_y,
                    "advance": round(layout_glyph.advance, 4),
                    "cell_bbox": list(layout_glyph.cell_bbox),
                    "ink_bbox": (
                        list(layout_glyph.ink_bbox)
                        if layout_glyph.ink_bbox is not None
                        else None
                    ),
                    "bitmap_sha256": rendered.mask_sha256 if rendered else None,
                    "bitmap_size": list(rendered.mask_size) if rendered else None,
                    "atlas_bbox": list(rendered.atlas_bbox) if rendered else None,
                }
            )
            break
    lines = []
    for line in artifact.layout.lines:
        lines.append(
            {
                "number": line.number,
                "logical_start": line.logical_start,
                "logical_end": line.logical_end,
                "baseline_y": line.baseline_y,
                "x_start": round(line.x_start, 4),
                "x_end": round(line.x_end, 4),
                "width": round(line.width, 4),
                "break_reason": line.break_reason,
                "forced_join_break": line.forced_join_break,
                "visual_order": line.visual_order,
                "visual_text": "".join(glyph.render_char for glyph in line.glyphs),
                "glyph_boundaries": [
                    {
                        "logical_index": glyph.logical_index,
                        "cell_bbox": list(glyph.cell_bbox),
                        "ink_bbox": list(glyph.ink_bbox) if glyph.ink_bbox else None,
                    }
                    for glyph in line.glyphs
                ],
            }
        )
    return {
        "cue_id": artifact.cue.id,
        "language": artifact.cue.language,
        "start_ms": artifact.cue.start_ms,
        "end_ms": artifact.cue.end_ms,
        "timecode": format_timecode(artifact.cue.start_ms),
        "text": artifact.cue.text,
        "style_id": artifact.cue.style_id,
        "font_path": artifact.layout.font_path,
        "font_size": artifact.layout.style.font_size,
        "line_height": float(artifact.layout.style.line_height),
        "safe_area": list(artifact.layout.style.safe_area),
        "paragraph_level": artifact.layout.shape.bidi.paragraph_level,
        "paragraph_direction": artifact.layout.shape.bidi.paragraph_direction,
        "visual_order": artifact.layout.shape.bidi.visual_to_logical,
        "visual_text": artifact.layout.shape.bidi.visual_text,
        "logical_to_visual": artifact.layout.shape.bidi.logical_to_visual,
        "bidi_chars": [
            character.to_dict() for character in artifact.layout.shape.bidi.chars
        ],
        "glyph_sequence": glyph_sequence,
        "line_breaks": [list(pair) for pair in artifact.layout.line_break_signature()],
        "lines": lines,
        "glyph_coordinates": glyph_coordinates,
        "image_sha256": artifact.image_sha256,
        "pixel_sha256": artifact.render.pixel_sha256,
        "image_size": list(artifact.render.image_size),
        "content_bbox": (
            list(artifact.render.content_bbox)
            if artifact.render.content_bbox is not None
            else None
        ),
    }


def state_truth(
    state_result: StateResult,
    full_artifacts: list[CueArtifact],
) -> dict[str, Any]:
    return {
        "state_id": state_result.state_id,
        "index": state_result.index,
        "schedule": state_result.state.to_dict(),
        "change": (
            state_result.application.to_dict()
            if state_result.application is not None
            else None
        ),
        "cues": {
            artifact.cue.id: artifact_truth(artifact)
            for artifact in sorted(full_artifacts, key=lambda item: item.cue.id)
        },
    }


def _write_state_outputs(
    state_result: StateResult,
    state_dir: Path,
    engine: LayoutEngine,
) -> None:
    state_dir.mkdir(parents=True, exist_ok=True)
    diagnostics_dir = state_dir / "diagnostics"
    diagnostics_dir.mkdir(parents=True, exist_ok=True)
    records: list[dict[str, Any]] = []
    anomalies_by_cue: dict[str, list[Anomaly]] = {}
    for anomaly in state_result.anomalies:
        anomalies_by_cue.setdefault(anomaly.cue_id, []).append(anomaly)
    for artifact in state_result.artifacts:
        cue_anomalies = anomalies_by_cue.get(artifact.cue.id, [])
        record = diagnostic_record(artifact, cue_anomalies)
        image_path = diagnostics_dir / f"{artifact.cue.id}.png"
        build_diagnostic_image(artifact, image_path, cue_anomalies)
        relative_image = image_path.relative_to(state_dir).as_posix()
        record["diagnostic_image"] = relative_image
        records.append(record)
    state_result.diagnostics = records
    write_json(state_dir / "diagnostic.json", records)
    write_diagnostic_index(diagnostics_dir, records)
    write_json(
        state_dir / "anomalies.json",
        [anomaly.to_dict() for anomaly in state_result.anomalies],
    )
    write_json(state_dir / "state.json", state_result.to_dict())
    write_json(
        state_dir / "image_sequence.json",
        [
            {
                "cue_id": artifact.cue.id,
                "start_ms": artifact.cue.start_ms,
                "end_ms": artifact.cue.end_ms,
                "timecode": format_timecode(artifact.cue.start_ms),
                "image_path": artifact.image_path,
                "image_sha256": artifact.image_sha256,
                "recomputed": artifact.recomputed,
                "reused_from": artifact.reused_from,
            }
            for artifact in state_result.artifacts
        ],
    )


def run_pipeline(
    project: Project,
    output_root: str | Path,
    write_ground_truth: bool = True,
) -> dict[str, Any]:
    root = Path(output_root)
    if root.exists():
        shutil.rmtree(root)
    root.mkdir(parents=True, exist_ok=True)
    save_project(project, root / "project.json")
    engine = LayoutEngine()
    state = initial_state(project)
    state_id = "state_000_initial"
    state_dir = root / "states" / state_id
    incremental = build_incremental_state(
        project,
        state,
        engine,
        previous=None,
        affected_ids={cue.id for cue in scheduled_subtitles(project, state)},
        image_dir=state_dir / "images",
        state_id=state_id,
        previous_state_id=None,
    )
    anomalies = [
        anomaly
        for artifact in incremental
        for anomaly in detect_anomalies(artifact.cue, artifact.layout)
    ]
    first = StateResult(
        state_id=state_id,
        index=0,
        state=state,
        application=None,
        artifacts=incremental,
        anomalies=anomalies,
        full_artifacts=build_full_state(
            project, state, engine, image_dir=None, state_id=state_id
        ),
    )
    states = [first]
    previous_artifacts = incremental

    for index, change in enumerate(project.changes, start=1):
        application = apply_change(project, state, change)
        state = application.state
        state_id = f"state_{index:03d}_{application.change_id}"
        state_dir = root / "states" / state_id
        incremental = build_incremental_state(
            project,
            state,
            engine,
            previous=previous_artifacts,
            affected_ids=application.affected_cue_ids,
            image_dir=state_dir / "images",
            state_id=state_id,
            previous_state_id=states[-1].state_id,
        )
        anomalies = [
            anomaly
            for artifact in incremental
            for anomaly in detect_anomalies(artifact.cue, artifact.layout)
        ]
        full = build_full_state(project, state, engine, image_dir=None, state_id=state_id)
        states.append(
            StateResult(
                state_id=state_id,
                index=index,
                state=state,
                application=application,
                artifacts=incremental,
                anomalies=anomalies,
                full_artifacts=full,
            )
        )
        previous_artifacts = incremental

    from .verify import compare_artifact_sets, determinism_check

    consistency_states = []
    for state_result in states:
        mismatches = compare_artifact_sets(
            expected=state_result.full_artifacts,
            actual=state_result.artifacts,
            direction="full_to_incremental",
        )
        deterministic = determinism_check(state_result.artifacts[0], engine)
        consistency_states.append(
            {
                "state_id": state_result.state_id,
                "ok": not mismatches and deterministic["ok"],
                "mismatch_count": len(mismatches),
                "mismatches": mismatches,
                "pixel_determinism": deterministic,
            }
        )
        _write_state_outputs(state_result, root / "states" / state_result.state_id, engine)

    truth = {
        "schema_version": 1,
        "generator": "broadcast_subtitle",
        "seed": project.seed,
        "project_name": project.name,
        "state_order": [state_result.state_id for state_result in states],
        "states": {
            state_result.state_id: state_truth(
                state_result, state_result.full_artifacts
            )
            for state_result in states
        },
    }
    if write_ground_truth:
        write_json(root / "ground_truth.json", truth)
    consistency = {
        "ok": all(item["ok"] for item in consistency_states),
        "states": consistency_states,
    }
    write_json(root / "consistency_report.json", consistency)

    final = states[-1]
    final_sequence = {
        "state_id": final.state_id,
        "active_version": final.state.active_version,
        "inserts": [insert.to_dict() for insert in final.state.active_inserts()],
        "cues": [
            {
                "cue_id": artifact.cue.id,
                "timecode": format_timecode(artifact.cue.start_ms),
                "image_path": artifact.image_path,
                "image_sha256": artifact.image_sha256,
                "reused_from": artifact.reused_from,
            }
            for artifact in final.artifacts
        ],
    }
    write_json(root / "final_image_sequence.json", final_sequence)
    timeline_report = {
        "project": project.name,
        "seed": project.seed,
        "canvas": project.canvas.to_dict(),
        "duration_ms": project.duration_ms,
        "scenes": [scene.to_dict() for scene in project.scenes],
        "voiceovers": [voiceover.to_dict() for voiceover in project.voiceovers],
        "sfx_points": [point.to_dict() for point in project.sfx_points],
        "initial_inserts": [
            insert.to_dict() for insert in initial_state(project).active_inserts()
        ],
        "final_active_version": final.state.active_version,
        "final_inserts": [
            insert.to_dict() for insert in final.state.active_inserts()
        ],
        "final_schedule": [
            {
                "cue_id": artifact.cue.id,
                "start_ms": artifact.cue.start_ms,
                "end_ms": artifact.cue.end_ms,
                "timecode": format_timecode(artifact.cue.start_ms),
                "end_timecode": format_timecode(artifact.cue.end_ms),
                "speaker": artifact.cue.speaker,
                "voiceover_id": artifact.cue.voiceover_id,
                "image_path": artifact.image_path,
            }
            for artifact in final.artifacts
        ],
    }
    write_json(root / "timeline.json", timeline_report)
    report = {
        "ok": consistency["ok"],
        "project": project.name,
        "seed": project.seed,
        "state_count": len(states),
        "cue_count_per_state": len(states[0].artifacts),
        "final_state": final.state_id,
        "final_active_version": final.state.active_version,
        "anomaly_counts": anomaly_counts(final.anomalies),
        "consistency_report": str(root / "consistency_report.json"),
        "ground_truth": str(root / "ground_truth.json") if write_ground_truth else None,
        "timeline": str(root / "timeline.json"),
        "states": [
            {
                "state_id": state_result.state_id,
                "change_type": (
                    state_result.application.change_type
                    if state_result.application
                    else "initial"
                ),
                "active_version": state_result.state.active_version,
                "recomputed_cue_ids": [
                    artifact.cue.id
                    for artifact in state_result.artifacts
                    if artifact.recomputed
                ],
                "reused_cue_ids": [
                    artifact.cue.id
                    for artifact in state_result.artifacts
                    if not artifact.recomputed
                ],
                "anomaly_counts": anomaly_counts(state_result.anomalies),
                "diagnostics": str(
                    root / "states" / state_result.state_id / "diagnostics" / "index.html"
                ),
            }
            for state_result in states
        ],
    }
    write_json(root / "run_report.json", report)
    return report
