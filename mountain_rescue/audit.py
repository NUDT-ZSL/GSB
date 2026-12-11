from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from .geo import project_to_frame, visibility_state
from .inputs import Direction, Task, wrap_deg
from .terrain import TerrainModel


CATEGORY_LABELS = {
    "condition_conflict": "条件冲突",
    "outline_break": "轮廓断裂",
    "landmark_misplacement": "地标错位",
}

CATEGORY_PRIORITY = {
    "condition_conflict": 0,
    "outline_break": 1,
    "landmark_misplacement": 2,
}

ISSUE_LABELS = {
    "missing_environment_text": "环境描述文本缺失",
    "missing_visibility": "地标可见性描述缺失",
    "pitch_beyond_coverage": "俯仰档超出地形摘要覆盖范围",
    "duplicate_azimuth": "方向序列存在重复方位角",
    "out_of_order": "方向序列方位角乱序",
    "text_terrain_conflict": "环境描述与地形摘要冲突",
    "terrain_gap": "地形摘要角向覆盖存在缺口",
    "no_terrain": "任务缺少可用地形摘要",
    "insufficient_overlap": "相邻方向重叠不足",
    "invalid_landmark_coordinate": "地标坐标无效",
    "unknown_landmark_reference": "方向引用了不存在的地标",
    "invalid_rescue_position": "呼救点坐标无效",
}

RIDGE_TERMS = ("山脊", "脊线", "山梁", "隆起", "高点", "山脊线", "ridge")
VALLEY_TERMS = ("沟谷", "山谷", "沟底", "谷地", "洼地", "低洼", "下切", "沟", "valley")
FLAT_TERMS = ("平坦", "平缓", "开阔平地", "flat")
HIDDEN_TERMS = ("不可见", "遮挡", "看不见", "hidden", "occluded")


@dataclass(slots=True)
class Finding:
    code: str
    category: str
    detail: str
    refs: list[str] = field(default_factory=list)
    locations: list[dict[str, Any]] = field(default_factory=list)
    regenerate: bool = False

    def payload(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "category": self.category,
            "category_label": CATEGORY_LABELS[self.category],
            "label": ISSUE_LABELS.get(self.code, self.code),
            "detail": self.detail,
            "refs": self.refs,
            "locations": self.locations,
            "regenerate": self.regenerate,
        }


@dataclass(slots=True)
class TextEntryAudit:
    entry_index: int
    text: str
    char_start: int
    char_end: int
    azimuth_deg: float
    terrain_segment_id: str
    text_kind: str
    terrain_kind: str
    conflict: bool
    detail: str = ""

    def payload(self) -> dict[str, Any]:
        return {
            "entry_index": self.entry_index,
            "text": self.text,
            "char_start": self.char_start,
            "char_end": self.char_end,
            "azimuth_deg": self.azimuth_deg,
            "terrain_segment_id": self.terrain_segment_id,
            "text_kind": self.text_kind,
            "terrain_kind": self.terrain_kind,
            "is_contradiction": self.conflict,
            "detail": self.detail,
        }


@dataclass(slots=True)
class AuditResult:
    status: str = "ok"
    category: str | None = None
    category_label: str | None = None
    reason_detail: str = ""
    refs: list[str] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)
    text_entries: list[TextEntryAudit] = field(default_factory=list)
    review_points: list[str] = field(default_factory=list)
    regenerate: bool = False

    @property
    def primary(self) -> Finding | None:
        return self.findings[0] if self.findings else None


def _split_text_entries(text: str) -> list[tuple[int, int, str]]:
    entries: list[tuple[int, int, str]] = []
    for match in re.finditer(r"[^。；;\n]+", text or ""):
        raw = match.group(0)
        stripped = raw.strip()
        if not stripped:
            continue
        left_padding = len(raw) - len(raw.lstrip())
        right_padding = len(raw) - len(raw.rstrip())
        start = match.start() + left_padding
        end = match.end() - right_padding
        entries.append((start, end, stripped))
    return entries


def _contains(text: str, terms: tuple[str, ...]) -> bool:
    lowered = text.lower()
    return any(term in lowered for term in terms)


def _entry_angle(
    entry_text: str,
    entry_index: int,
    entry_count: int,
    direction: Direction,
    task: Task,
) -> float:
    match = re.search(r"(?:方位角|azimuth|bearing)\s*[:：]?\s*(\d+(?:\.\d+)?)", entry_text, re.I)
    if match:
        return wrap_deg(float(match.group(1)))
    for segment in task.terrain_segments:
        if segment.segment_id and segment.segment_id in entry_text:
            return segment.center_deg
    offset = 0.0
    if entry_count > 1:
        offset = (entry_index / (entry_count - 1) - 0.5) * direction.frame.horizontal_fov_deg * 0.7
    return wrap_deg(direction.azimuth_deg + offset)


def _side_terrain_kind(
    terrain: TerrainModel, angle: float, direction: Direction, side: str
) -> str:
    offset = direction.frame.horizontal_fov_deg * 0.22
    sample_angle = wrap_deg(angle + (offset if side == "right" else -offset))
    return terrain.kind_at(sample_angle)


def _text_side_claims(text: str) -> dict[str, str]:
    claims: dict[str, str] = {}
    pattern = re.compile(
        "|".join(
            re.escape(term)
            for term in sorted(RIDGE_TERMS + VALLEY_TERMS, key=len, reverse=True)
        ),
        re.I,
    )
    for match in pattern.finditer(text):
        term = match.group(0).lower()
        kind = "ridge" if any(term == item for item in RIDGE_TERMS) else "valley"
        window = text[max(0, match.start() - 7) : min(len(text), match.end() + 7)]
        mentioned = [
            side
            for side in ("left", "right")
            if ("左" if side == "left" else "右") in window
        ]
        if len(mentioned) != 1:
            continue
        side = mentioned[0]
        if side in claims and claims[side] != kind:
            claims[side] = "mixed"
        else:
            claims[side] = kind
    return claims


def audit_text_entries(
    task: Task, terrain: TerrainModel, direction: Direction
) -> tuple[list[TextEntryAudit], list[Finding]]:
    entries = _split_text_entries(direction.environment_text)
    audits: list[TextEntryAudit] = []
    findings: list[Finding] = []
    for index, (start, end, text) in enumerate(entries):
        angle = _entry_angle(text, index, len(entries), direction, task)
        segment = terrain.segment_at(angle)
        segment_id = segment.segment_id if segment else "terrain-unsegmented"
        terrain_kind = terrain.kind_at(angle)
        text_kind = "unknown"
        conflict = False
        detail = ""
        has_ridge = _contains(text, RIDGE_TERMS)
        has_valley = _contains(text, VALLEY_TERMS)
        side_claims = _text_side_claims(text)
        if side_claims and "mixed" not in side_claims.values():
            text_kind = "ridge" if "ridge" in side_claims.values() else "valley"
            for side, claimed_kind in side_claims.items():
                actual_kind = _side_terrain_kind(terrain, angle, direction, side)
                if claimed_kind != actual_kind and actual_kind in {"ridge", "valley"}:
                    conflict = True
                    detail = (
                        f"环境描述第{index + 1}条称{'左' if side == 'left' else '右'}侧"
                        f"为{claimed_kind}，但地形分段{segment_id}同侧判为{actual_kind}"
                    )
                    break
        elif has_ridge and has_valley:
            text_kind = "mixed"
        elif has_ridge:
            text_kind = "ridge"
            conflict = terrain_kind == "valley"
        elif has_valley:
            text_kind = "valley"
            conflict = terrain_kind == "ridge"
        elif _contains(text, FLAT_TERMS):
            text_kind = "flat"
            local_indices = terrain._indices_for_span(angle, 16.0)
            relief = float(
                terrain.smooth_heights[local_indices].max()
                - terrain.smooth_heights[local_indices].min()
            )
            conflict = relief > 70.0
        if conflict and not detail:
            detail = (
                f"环境描述第{index + 1}条指向{text_kind}，"
                f"但地形分段{segment_id}在该方位判为{terrain_kind}"
            )
            findings.append(
                Finding(
                    code="text_terrain_conflict",
                    category="condition_conflict",
                    detail=detail,
                    refs=[segment_id],
                    locations=[
                        {
                            "entry_index": index,
                            "char_start": start,
                            "char_end": end,
                            "text": text,
                            "terrain_segment_id": segment_id,
                            "azimuth_deg": angle,
                        }
                    ],
                )
            )
        audits.append(
            TextEntryAudit(
                entry_index=index,
                text=text,
                char_start=start,
                char_end=end,
                azimuth_deg=angle,
                terrain_segment_id=segment_id,
                text_kind=text_kind,
                terrain_kind=terrain_kind,
                conflict=conflict,
                detail=detail,
            )
        )
    return audits, findings


def _landmark_visibility(
    direction: Direction, landmark_id: str, task: Task
) -> str:
    if landmark_id in direction.landmark_visibility:
        return direction.landmark_visibility[landmark_id].strip()
    for landmark in task.landmarks:
        if landmark.landmark_id == landmark_id:
            return landmark.visibility
    return ""


def audit_direction(
    task: Task,
    terrain: TerrainModel,
    direction: Direction,
    neighbor_overlaps: list[float],
) -> AuditResult:
    result = AuditResult()
    findings: list[Finding] = []
    fov = direction.frame.horizontal_fov_deg

    if direction.sequence_issue:
        issue = direction.sequence_issue
        code = str(issue.get("kind", "out_of_order"))
        findings.append(
            Finding(
                code=code,
                category="condition_conflict",
                detail=(
                    f"终端上报序列第{int(issue.get('reported_index', 0)) + 1}帧"
                    f"存在{ISSUE_LABELS.get(code, code)}"
                ),
                refs=["sequence"],
                locations=[issue],
                regenerate=False,
            )
        )

    if not (direction.environment_text or "").strip():
        findings.append(
            Finding(
                code="missing_environment_text",
                category="condition_conflict",
                detail=f"方向{direction.direction_id}缺少环境描述文本",
                refs=[direction.direction_id],
                locations=[{"field": "environment_text", "direction_id": direction.direction_id}],
            )
        )

    text_audits, text_findings = audit_text_entries(task, terrain, direction)
    result.text_entries = text_audits
    findings.extend(text_findings)

    if not task.terrain_segments:
        findings.append(
            Finding(
                code="no_terrain",
                category="outline_break",
                detail=f"任务{task.task_id}没有地形摘要，无法形成连续轮廓",
                refs=["terrain"],
                regenerate=False,
            )
        )
    else:
        coverage = terrain.coverage_fraction(direction.azimuth_deg, fov)
        if coverage < 0.999:
            segment_ids = terrain.segment_ids_in_frame(direction.azimuth_deg, fov)
            gaps = terrain.gap_spans(direction.azimuth_deg, fov)
            findings.append(
                Finding(
                    code="terrain_gap",
                    category="outline_break",
                    detail=(
                        f"方向{direction.direction_id}画幅内地形覆盖率为{coverage:.4f}，"
                        "缺口由相邻分段插值补齐并标记替代参照"
                    ),
                    refs=segment_ids or ["terrain"],
                    locations=gaps,
                    regenerate=True,
                )
            )
        pitch_min, pitch_max = terrain.pitch_range(direction.azimuth_deg, fov)
        if direction.pitch_deg < pitch_min - 1e-6 or direction.pitch_deg > pitch_max + 1e-6:
            segment_ids = terrain.segment_ids_in_frame(direction.azimuth_deg, fov)
            findings.append(
                Finding(
                    code="pitch_beyond_coverage",
                    category="condition_conflict",
                    detail=(
                        f"方向{direction.direction_id}俯仰档{direction.pitch_deg:g}°"
                        f"超出地形覆盖[{pitch_min:g}, {pitch_max:g}]°"
                    ),
                    refs=segment_ids or ["terrain"],
                    locations=[
                        {
                            "field": "pitch_deg",
                            "value": direction.pitch_deg,
                            "coverage_min_deg": pitch_min,
                            "coverage_max_deg": pitch_max,
                            "terrain_segment_ids": segment_ids,
                        }
                    ],
                )
            )

    minimum_overlap = min(neighbor_overlaps) if neighbor_overlaps else fov
    if minimum_overlap <= max(0.5, fov * 0.05):
        findings.append(
            Finding(
                code="insufficient_overlap",
                category="outline_break",
                detail=(
                    f"方向{direction.direction_id}与相邻方向最小重叠仅"
                    f"{minimum_overlap:.2f}°，不足以比对同一山脊段"
                ),
                refs=terrain.segment_ids_in_frame(direction.azimuth_deg, fov)
                or ["adjacent-frame"],
                regenerate=True,
            )
        )

    known_landmark_ids = {landmark.landmark_id for landmark in task.landmarks}
    for referenced_id in direction.landmark_visibility:
        if referenced_id not in known_landmark_ids:
            findings.append(
                Finding(
                    code="unknown_landmark_reference",
                    category="landmark_misplacement",
                    detail=f"方向{direction.direction_id}引用了不存在的地标{referenced_id}",
                    refs=[referenced_id],
                )
            )

    for landmark in task.landmarks:
        bearing = terrain.landmark_bearing(landmark)
        if bearing is None:
            explicitly_referenced = landmark.landmark_id in direction.landmark_visibility
            if explicitly_referenced:
                findings.append(
                    Finding(
                        code="invalid_landmark_coordinate",
                        category="landmark_misplacement",
                        detail=f"地标{landmark.landmark_id}坐标无效，无法投影到画幅",
                        refs=[landmark.landmark_id],
                        locations=[
                            {
                                "landmark_id": landmark.landmark_id,
                                "fields": ["lat", "lon"],
                            }
                        ],
                    )
                )
            continue
        projection = project_to_frame(
            bearing,
            direction.azimuth_deg,
            direction.frame.horizontal_fov_deg,
            direction.frame.width,
        )
        if not projection["inside_frame"]:
            continue
        visibility = _landmark_visibility(direction, landmark.landmark_id, task)
        if visibility_state(visibility) == "missing":
            findings.append(
                Finding(
                    code="missing_visibility",
                    category="condition_conflict",
                    detail=(
                        f"方向{direction.direction_id}画幅内的地标"
                        f"{landmark.landmark_id}缺少可见性描述字段"
                        "（landmark_visibility[landmark_id] 或 landmarks.visibility）"
                    ),
                    refs=[landmark.landmark_id],
                    locations=[
                        {
                            "landmark_id": landmark.landmark_id,
                            "fields": [
                                f"landmark_visibility[{landmark.landmark_id}]",
                                "landmarks.visibility",
                            ],
                        }
                    ],
                )
            )

    rescue_bearing = terrain.rescue_bearing()
    if rescue_bearing is None and task.rescue_point.lat == 0.0 and task.rescue_point.lon == 0.0:
        findings.append(
            Finding(
                code="invalid_rescue_position",
                category="landmark_misplacement",
                detail="呼救点缺少有效经纬度，无法标注预估位置",
                refs=["rescue-point"],
            )
        )

    findings.sort(
        key=lambda item: (
            CATEGORY_PRIORITY.get(item.category, 9),
            ISSUE_LABELS.get(item.code, item.code),
        )
    )
    result.findings = findings
    if findings:
        primary = findings[0]
        result.status = "alternative"
        result.category = primary.category
        result.category_label = CATEGORY_LABELS[primary.category]
        result.reason_detail = primary.detail
        result.refs = []
        for finding in findings:
            for ref in finding.refs:
                if ref not in result.refs:
                    result.refs.append(ref)
        result.regenerate = any(finding.regenerate for finding in findings)
        for finding in findings:
            label = ISSUE_LABELS.get(finding.code, finding.code)
            refs = "、".join(finding.refs) if finding.refs else "无"
            result.review_points.append(f"{label}：{finding.detail}；复核引用 {refs}")
    else:
        result.review_points = [
            f"方向{direction.direction_id}逐方向脊线、相邻轮廓、地标投影与呼救点标注一致"
        ]
    return result


def audit_task(
    task: Task, terrain: TerrainModel
) -> tuple[dict[str, AuditResult], list[Direction]]:
    ordered = sorted(
        task.directions, key=lambda item: (item.azimuth_deg, item.reported_index)
    )
    overlaps: dict[str, list[float]] = {direction.direction_id: [] for direction in task.directions}
    if len(ordered) > 1:
        for index, direction in enumerate(ordered):
            next_direction = ordered[(index + 1) % len(ordered)]
            delta = (
                next_direction.azimuth_deg - direction.azimuth_deg
                if index + 1 < len(ordered)
                else next_direction.azimuth_deg + 360.0 - direction.azimuth_deg
            )
            overlap = min(
                direction.frame.horizontal_fov_deg,
                next_direction.frame.horizontal_fov_deg,
            ) - abs(delta)
            overlaps[direction.direction_id].append(overlap)
            overlaps[next_direction.direction_id].append(overlap)
    results: dict[str, AuditResult] = {}
    for direction in task.directions:
        results[direction.direction_id] = audit_direction(
            task, terrain, direction, overlaps[direction.direction_id]
        )
    return results, ordered
