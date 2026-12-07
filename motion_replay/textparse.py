"""动作文本切分、阶段语义抽取、三链条件向量与可定位对齐告警（要求 2）。

原则：只输出文本中真实出现的阶段；缺失阶段与顺序矛盾只产生带位置的告警，
绝不静默补全未出现的阶段。
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any

import numpy as np

from .config import text_sha256
from .motion_lib import (
    STAGE_CANONICAL_ORDER,
    STAGE_CN,
    STAGE_IDS,
    chain_gates_from_text,
    match_amplitude,
    match_orientation,
)

CONDITION_COMPONENTS = [
    "stage_prepare",
    "stage_takeoff",
    "stage_flight",
    "stage_landing",
    "stage_progress",
    "orientation_yaw_norm",
    "amplitude",
    "chain_root",
    "chain_left",
    "chain_right",
    "gate_arm_l",
    "gate_arm_r",
    "gate_leg_l",
    "gate_leg_r",
    "orientation_code",
    "ordinal_norm",
    "semantic_energy",
    "bias",
]
CONDITION_DIM = len(CONDITION_COMPONENTS)

_RANGE_RE = re.compile(r"第?\s*(\d{1,3})\s*[-–—~至到]\s*(\d{1,3})\s*帧?")
_LABEL_PATTERNS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("prepare", ("预备阶段", "预备", "准备阶段", "准备", "蓄力", "下蹲")),
    ("takeoff", ("起跳阶段", "起跳", "蹬地", "蹬伸", "起飞")),
    ("flight", ("腾空阶段", "腾空", "空中", "滞空", "飞行")),
    ("landing", ("落地阶段", "落地", "着地", "缓冲", "着陆")),
)
_SENTENCE_SEGMENT_RE = re.compile(r"[^。；;！!？?]+")


@dataclass
class StageCondition:
    stage_id: str
    ordinal: int  # 在文本中出现的先后序号（0 起）
    label_cn: str
    start_frame: int | None  # 0-based 含端点
    end_frame: int | None
    orientation_word: str | None
    yaw_deg: float
    amplitude: float
    amplitude_word: str
    gates: dict[str, float]
    clause_index: int
    char_start: int
    char_end: int
    clause_text: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class AlignmentWarning:
    code: str
    severity: str  # warning / error
    message: str
    stage_id: str | None = None
    location: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class AlignmentResult:
    text: str
    text_hash: str
    num_frames: int | None
    stages: list[StageCondition]
    warnings: list[AlignmentWarning]

    def stage_by_id(self, stage_id: str) -> StageCondition | None:
        for stage in self.stages:
            if stage.stage_id == stage_id:
                return stage
        return None

    def condition_matrix(self, num_frames: int | None = None) -> np.ndarray:
        """展开为逐帧条件向量 (N, CONDITION_DIM)；未覆盖帧为中性偏置。"""
        n = int(num_frames or self.num_frames or 0)
        if n <= 0:
            raise ValueError("构造条件向量需要正的帧数")
        matrix = np.zeros((n, CONDITION_DIM), dtype=float)
        matrix[:, CONDITION_COMPONENTS.index("bias")] = 1.0
        for stage in self.stages:
            if stage.start_frame is None or stage.end_frame is None:
                continue
            start = max(0, stage.start_frame)
            end = min(n - 1, stage.end_frame)
            if end < start:
                continue
            canon = STAGE_CANONICAL_ORDER[stage.stage_id]
            yaw_norm = np.clip(stage.yaw_deg / 180.0, -1.0, 1.0)
            ori_code = _orientation_code(stage.yaw_deg) / 6.0
            energy = stage.amplitude * 0.5 * (
                stage.gates.get("arm_l", 0.0) + stage.gates.get("leg_l", 0.0)
            )
            for f in range(start, end + 1):
                u = 0.0 if end == start else (f - start) / (end - start)
                row = matrix[f]
                row[canon] = 1.0
                row[CONDITION_COMPONENTS.index("stage_progress")] = u
                row[CONDITION_COMPONENTS.index("orientation_yaw_norm")] = yaw_norm
                row[CONDITION_COMPONENTS.index("amplitude")] = stage.amplitude
                row[CONDITION_COMPONENTS.index("chain_root")] = stage.gates.get("root", 1.0)
                row[CONDITION_COMPONENTS.index("chain_left")] = stage.gates.get("left", 1.0)
                row[CONDITION_COMPONENTS.index("chain_right")] = stage.gates.get("right", 1.0)
                row[CONDITION_COMPONENTS.index("gate_arm_l")] = stage.gates.get("arm_l", 0.0)
                row[CONDITION_COMPONENTS.index("gate_arm_r")] = stage.gates.get("arm_r", 0.0)
                row[CONDITION_COMPONENTS.index("gate_leg_l")] = stage.gates.get("leg_l", 0.0)
                row[CONDITION_COMPONENTS.index("gate_leg_r")] = stage.gates.get("leg_r", 0.0)
                row[CONDITION_COMPONENTS.index("orientation_code")] = ori_code
                row[CONDITION_COMPONENTS.index("ordinal_norm")] = stage.ordinal / max(1, len(self.stages) - 1)
                row[CONDITION_COMPONENTS.index("semantic_energy")] = energy
                row[CONDITION_COMPONENTS.index("bias")] = 1.0
        return matrix

    def condition_summary(self) -> dict[str, Any]:
        """写入参数快照的文本条件摘要。"""
        return {
            "text_sha256": self.text_hash,
            "num_frames_hint": self.num_frames,
            "stage_count": len(self.stages),
            "stage_ids_in_text_order": [s.stage_id for s in self.stages],
            "stages": [
                {
                    "stage_id": s.stage_id,
                    "label_cn": s.label_cn,
                    "ordinal": s.ordinal,
                    "start_frame": s.start_frame,
                    "end_frame": s.end_frame,
                    "orientation_word": s.orientation_word,
                    "yaw_deg": s.yaw_deg,
                    "amplitude": s.amplitude,
                    "amplitude_word": s.amplitude_word,
                    "gates": s.gates,
                    "location": {
                        "clause_index": s.clause_index,
                        "char_start": s.char_start,
                        "char_end": s.char_end,
                    },
                }
                for s in self.stages
            ],
            "warning_count": len(self.warnings),
            "warning_codes": [w.code for w in self.warnings],
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "text_hash": self.text_hash,
            "num_frames": self.num_frames,
            "condition_dim": CONDITION_DIM,
            "condition_components": CONDITION_COMPONENTS,
            "stages": [s.to_dict() for s in self.stages],
            "warnings": [w.to_dict() for w in self.warnings],
        }


def _orientation_code(yaw_deg: float) -> int:
    table = {0.0: 0, -25.0: 1, 25.0: 2, -90.0: 3, 90.0: 4, 180.0: 5}
    return table.get(round(yaw_deg, 6), 6)


def _find_stage_label(clause: str) -> tuple[str, str, int, int] | None:
    """返回 (canonical_id, 命中词, 词在子句内起, 止)；优先“为”之后的阶段名。"""
    best: tuple[str, str, int, int] | None = None
    for canonical, aliases in _LABEL_PATTERNS:
        for alias in aliases:
            pos = clause.find(alias)
            if pos >= 0:
                candidate = (canonical, alias, pos, pos + len(alias))
                # “为<标签>”优先级最高
                prefix = clause[max(0, pos - 2):pos]
                if "为" in prefix:
                    return candidate
                if best is None:
                    best = candidate
    return best


def _is_stage_declaration(clause: str, label: tuple[str, str, int, int]) -> bool:
    """只有显式阶段声明（“为X阶段”/“X阶段”）或与帧范围共现才算阶段切分点。

    这样标题（如“原地起跳”）与关键帧标注（如“预备最低点约第29帧”）不会被
    误切成动作阶段；自然语言中无范围的显式“<阶段>阶段”描述仍可识别。
    """
    _stage_id, alias, rel_start, rel_end = label
    if clause[rel_end : rel_end + 2] == "阶段":
        return True
    prefix = clause[max(0, rel_start - 3) : rel_start]
    if "为" in prefix:
        return True
    return bool(_RANGE_RE.search(clause))


def _iter_clauses(text: str):
    """按换行/句读切分子句，同时给出在全文中的字符起始偏移、结束偏移与行号。"""
    line_no = 0
    cursor = 0
    for line in text.splitlines(keepends=True):
        line_no += 1
        line_start = cursor
        cursor += len(line)
        body = line.rstrip("\r\n")
        for match in _SENTENCE_SEGMENT_RE.finditer(body):
            clause = match.group(0)
            if clause.strip():
                yield (
                    line_no,
                    line_start + match.start(),
                    clause,
                    line_start + match.end(),
                )


def parse_action_text(text: str, num_frames: int | None = None) -> AlignmentResult:
    """解析动作文本为有序阶段条件与对齐告警。"""
    warnings: list[AlignmentWarning] = []
    stages: list[StageCondition] = []
    seen_stage_ids: set[str] = set()
    clause_index = -1

    for line_no, line_start, clause, clause_end in _iter_clauses(text):
        label_hit = _find_stage_label(clause)
        range_match = _RANGE_RE.search(clause)
        if label_hit is None and range_match is None:
            continue
        clause_index += 1

        if label_hit is None:
            warnings.append(
                AlignmentWarning(
                    code="STAGE_LABEL_MISSING",
                    severity="warning",
                    message=f"子句含帧范围但未识别出动作阶段名：{clause.strip()[:40]}",
                    location={
                        "line": line_no,
                        "char_start": line_start,
                        "char_end": clause_end,
                        "clause": clause.strip()[:80],
                    },
                )
            )
            continue

        if not _is_stage_declaration(clause, label_hit):
            # 标题/关键帧标注等仅提及阶段词、并非阶段切分声明的子句：忽略但不留阶段
            continue

        stage_id, alias, rel_start, rel_end = label_hit
        char_start = line_start + rel_start
        char_end = line_start + rel_end

        start_frame = end_frame = None
        if range_match is not None:
            lo_h, hi_h = int(range_match.group(1)), int(range_match.group(2))
            if lo_h > hi_h:
                warnings.append(
                    AlignmentWarning(
                        code="FRAME_RANGE_REVERSED",
                        severity="warning",
                        message=f"阶段 {STAGE_CN[stage_id]} 的帧范围端点颠倒：第{lo_h}-{hi_h}帧",
                        stage_id=stage_id,
                        location={"line": line_no, "char_start": char_start, "char_end": char_end},
                    )
                )
                lo_h, hi_h = hi_h, lo_h
            start_frame, end_frame = lo_h - 1, hi_h - 1
            if num_frames is not None and (end_frame >= num_frames or start_frame < 0):
                warnings.append(
                    AlignmentWarning(
                        code="FRAME_RANGE_OUT_OF_BOUNDS",
                        severity="warning",
                        message=(
                            f"阶段 {STAGE_CN[stage_id]} 的帧范围 0-based [{start_frame},{end_frame}] "
                            f"超出轨迹帧数 {num_frames}"
                        ),
                        stage_id=stage_id,
                        location={"line": line_no, "char_start": char_start, "char_end": char_end},
                    )
                )

        if stage_id in seen_stage_ids:
            warnings.append(
                AlignmentWarning(
                    code="STAGE_DUPLICATE",
                    severity="warning",
                    message=f"阶段 {STAGE_CN[stage_id]}（{stage_id}）在文本中重复出现，保留首次定位",
                    stage_id=stage_id,
                    location={"line": line_no, "char_start": char_start, "char_end": char_end},
                )
            )
            continue
        seen_stage_ids.add(stage_id)

        yaw, ori_word = match_orientation(clause)
        if yaw is None:
            yaw, ori_word = 0.0, None
        amplitude, amp_word = match_amplitude(clause)
        gates = chain_gates_from_text(clause, stage_id)

        stages.append(
            StageCondition(
                stage_id=stage_id,
                ordinal=len(stages),
                label_cn=STAGE_CN[stage_id],
                start_frame=start_frame,
                end_frame=end_frame,
                orientation_word=ori_word,
                yaw_deg=yaw,
                amplitude=amplitude,
                amplitude_word=amp_word,
                gates=gates,
                clause_index=clause_index,
                char_start=char_start,
                char_end=char_end,
                clause_text=clause.strip(),
            )
        )

    if not stages:
        warnings.append(
            AlignmentWarning(
                code="NO_STAGE_FOUND",
                severity="error",
                message="动作文本中未识别到任何有序动作阶段，无法构建阶段条件向量",
                location={"char_start": 0, "char_end": len(text)},
            )
        )

    _check_missing_stages(stages, warnings)
    _check_order_contradiction(stages, warnings)
    _check_coverage_gaps(stages, warnings, num_frames)

    return AlignmentResult(
        text=text,
        text_hash=text_sha256(text),
        num_frames=num_frames,
        stages=stages,
        warnings=warnings,
    )


def _check_missing_stages(
    stages: list[StageCondition], warnings: list[AlignmentWarning]
) -> None:
    present = {s.stage_id for s in stages}
    for stage_id in STAGE_IDS:
        if stage_id not in present:
            warnings.append(
                AlignmentWarning(
                    code="STAGE_MISSING",
                    severity="warning",
                    message=(
                        f"文本缺少 canonical 阶段“{STAGE_CN[stage_id]}”（{stage_id}）；"
                        "不静默补全该阶段，条件向量仅覆盖实际出现的阶段"
                    ),
                    stage_id=stage_id,
                    location={},
                )
            )


def _check_order_contradiction(
    stages: list[StageCondition], warnings: list[AlignmentWarning]
) -> None:
    for i, earlier in enumerate(stages):
        for later in stages[i + 1 :]:
            rank_earlier = STAGE_CANONICAL_ORDER[earlier.stage_id]
            rank_later = STAGE_CANONICAL_ORDER[later.stage_id]
            text_inverted = rank_earlier > rank_later
            range_inverted = (
                earlier.start_frame is not None
                and later.start_frame is not None
                and earlier.start_frame > later.start_frame
            )
            if text_inverted or range_inverted:
                warnings.append(
                    AlignmentWarning(
                        code="STAGE_ORDER_CONTRADICTION",
                        severity="warning",
                        message=(
                            f"阶段顺序矛盾：文本中“{earlier.label_cn}”( ordinal {earlier.ordinal} ) "
                            f"出现在“{later.label_cn}”( ordinal {later.ordinal} )之前，"
                            f"但 canonical 顺序应为 "
                            f"{' → '.join(STAGE_CN[s] for s in STAGE_IDS)}"
                        ),
                        stage_id=later.stage_id,
                        location={
                            "earlier": {
                                "stage": earlier.stage_id,
                                "char_start": earlier.char_start,
                                "char_end": earlier.char_end,
                            },
                            "later": {
                                "stage": later.stage_id,
                                "char_start": later.char_start,
                                "char_end": later.char_end,
                            },
                        },
                    )
                )


def _check_coverage_gaps(
    stages: list[StageCondition],
    warnings: list[AlignmentWarning],
    num_frames: int | None,
) -> None:
    ranged = [s for s in stages if s.start_frame is not None and s.end_frame is not None]
    for stage in sorted(ranged, key=lambda s: s.start_frame or 0):
        if num_frames is not None and stage.end_frame is not None and stage.end_frame >= num_frames:
            pass
    ordered = sorted(ranged, key=lambda s: s.start_frame or 0)
    if num_frames is not None and ordered:
        first = ordered[0]
        if first.start_frame and first.start_frame > 0:
            warnings.append(
                AlignmentWarning(
                    code="STAGE_COVERAGE_GAP",
                    severity="warning",
                    message=f"帧 0..{first.start_frame - 1} 未被任何文本阶段覆盖",
                    location={"frames": [0, first.start_frame - 1]},
                )
            )
        last = ordered[-1]
        if last.end_frame is not None and last.end_frame < num_frames - 1:
            warnings.append(
                AlignmentWarning(
                    code="STAGE_COVERAGE_GAP",
                    severity="warning",
                    message=f"帧 {last.end_frame + 1}..{num_frames - 1} 未被任何文本阶段覆盖",
                    location={"frames": [last.end_frame + 1, num_frames - 1]},
                )
            )
    for prev, nxt in zip(ordered, ordered[1:]):
        if prev.end_frame is None or nxt.start_frame is None:
            continue
        gap_start = prev.end_frame + 1
        gap_end = nxt.start_frame - 1
        if gap_start <= gap_end:
            warnings.append(
                AlignmentWarning(
                    code="STAGE_COVERAGE_GAP",
                    severity="warning",
                    message=(
                        f"阶段“{prev.label_cn}”与“{nxt.label_cn}”之间存在未覆盖帧 "
                        f"{gap_start}..{gap_end}（{gap_end - gap_start + 1} 帧）"
                    ),
                    location={"frames": [gap_start, gap_end]},
                )
            )
