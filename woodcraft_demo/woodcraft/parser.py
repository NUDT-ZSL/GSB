"""工序步骤解析器。

读取含动作动词、工具名称、加工部位与循环次数的工序文本，按书写顺序编号，
产出步骤表。未知工具名 / 缺循环次数（以及缺单次行程）时收集
E_STEP_PARSE 问题，指明文件行号与缺失字段，不在此层抛异常，便于一次性
报告全部错误。
"""
from __future__ import annotations

import hashlib
import math
import re
from typing import Optional

from .config import BusinessCode, MIN_FRAMES_PER_STROKE, MM_PER_FRAME
from .errors import ParseIssue
from .model import ParseResult, Step, WorkpieceDims
from .tools import (
    ACTION_DEFAULT_DIRECTION,
    PART_ANCHOR_KEYWORDS,
    TOOL_REGISTRY,
    match_tool,
)


_DIM_PATTERNS = {
    "length_mm": re.compile(r"长\s*(\d+(?:\.\d+)?)\s*(?:mm|毫米)"),
    "width_mm": re.compile(r"宽\s*(\d+(?:\.\d+)?)\s*(?:mm|毫米)"),
    "thickness_mm": re.compile(r"厚\s*(\d+(?:\.\d+)?)\s*(?:mm|毫米)"),
}

_LEADING_NO = re.compile(r"^\s*(\d+)\s*[.、\)]\s*")
_ACTION_RE = re.compile(r"动作\s*[：:]\s*([^；;。\n]+)")
_TOOL_FIELD_RE = re.compile(r"工具\s*[：:]\s*([^；;，,。\n]+)")
_PART_RE = re.compile(r"部位\s*[：:]\s*([^；;。\n]+)")
_CYCLES_RE = re.compile(r"循环次数\s*[：:]\s*(\d+)")
_CYCLES_LOOSE_RE = re.compile(r"循环\s*(\d+)\s*次")
_STROKE_RE = re.compile(r"单次行程\s*[：:]\s*(\d+(?:\.\d+)?)\s*(?:mm|毫米)?")
_ANCHOR_RE = re.compile(r"锚点\s*s\s*=\s*([0-9]+(?:\.[0-9]+)?)\s*[,，\s]\s*t\s*=\s*([0-9]+(?:\.[0-9]+)?)")
_AXIS_RE = re.compile(r"沿\s*([+-]?)\s*([XYZxyz])\s*轴")
_AXIS_LOOSE_RE = re.compile(r"沿\s*([+-]?)\s*([XYZxyz])(?![A-Za-z])")
_VECTOR_RE = re.compile(r"(?:方向向量|斜向|主方向)\s*[（(]\s*([-+0-9.eE\s,，]+?)\s*[)）]")


def frames_per_stroke(stroke_mm: float) -> int:
    """由单次行程（毫米）与采样密度推算单个单程的帧数。"""
    return max(MIN_FRAMES_PER_STROKE, int(math.ceil(stroke_mm / MM_PER_FRAME)))


def expected_frame_count(cycles: int, stroke_mm: float) -> int:
    """期望帧数 = 循环次数 × 每循环帧数；每循环含工作行程与返回各一个单程。"""
    return cycles * 2 * frames_per_stroke(stroke_mm)


def parse_direction(line: str, fallback: tuple[float, float, float]) -> tuple[tuple[float, float, float], str]:
    """从行文本解析主运动方向（工件坐标系单位向量）。

    支持 `沿 +X 轴`、`沿 -Y`、`方向向量 (0.7071,0.7071,0)`、`斜向(1,0,0)`。
    无法解析时使用工具/动作兜底方向。
    """
    m = _VECTOR_RE.search(line)
    if m:
        nums = [float(x) for x in re.split(r"[\s,，]+", m.group(1).strip()) if x]
        if len(nums) == 2:
            nums = [nums[0], nums[1], 0.0]
        if len(nums) == 3:
            norm = math.sqrt(sum(v * v for v in nums))
            if norm > 1e-9:
                vec = tuple(v / norm for v in nums)  # type: ignore[return-value]
                label = "(" + ",".join(f"{v:.4f}" for v in vec) + ")"
                return vec, label
    m = _AXIS_RE.search(line) or _AXIS_LOOSE_RE.search(line)
    if m:
        sign = -1.0 if m.group(1) == "-" else 1.0
        axis = m.group(2).upper()
        idx = {"X": 0, "Y": 1, "Z": 2}[axis]
        vec = [0.0, 0.0, 0.0]
        vec[idx] = sign
        label = f"{'+' if sign > 0 else '-'}{axis}"
        return tuple(vec), label
    return fallback, f"默认{fallback_label(fallback)}"


def fallback_label(vec: tuple[float, float, float]) -> str:
    for name, idx in (("X", 0), ("Y", 1), ("Z", 2)):
        if abs(vec[idx]) > 0.999:
            return f"{'+' if vec[idx] > 0 else '-'}{name}"
    return "(" + ",".join(f"{v:.3f}" for v in vec) + ")"


def parse_workpiece_dims(text: str) -> Optional[WorkpieceDims]:
    values: dict[str, float] = {}
    for key, pattern in _DIM_PATTERNS.items():
        m = pattern.search(text)
        if not m:
            return None
        values[key] = float(m.group(1))
    return WorkpieceDims(**values)


def _extract_anchor(part_text: str, line: str) -> tuple[Optional[tuple[float, float]], str]:
    m = _ANCHOR_RE.search(line)
    if m:
        s = min(1.0, max(0.0, float(m.group(1))))
        t = min(1.0, max(0.0, float(m.group(2))))
        return (s, t), "text"
    for keyword, anchor in PART_ANCHOR_KEYWORDS:
        if keyword in part_text:
            return anchor, "keyword"
    return (0.5, 0.5), "default"


def _is_step_line(line: str) -> bool:
    stripped = line.strip()
    if not stripped or stripped.startswith("#"):
        return False
    if _LEADING_NO.match(line):
        return True
    if _ACTION_RE.search(line) and _TOOL_FIELD_RE.search(line):
        return True
    return False


def parse_process_text(text: str) -> ParseResult:
    """解析工序文本，返回步骤表与全部 E_STEP_PARSE 问题。"""
    result = ParseResult(text_sha256=hashlib.sha256(text.encode("utf-8")).hexdigest())
    result.workpiece = parse_workpiece_dims(text)

    lines = text.splitlines()
    step_line_numbers = [i for i, line in enumerate(lines) if _is_step_line(line)]
    for order, line_idx in enumerate(step_line_numbers, start=1):
        line_no = line_idx + 1  # 1-based 文件行号
        line = lines[line_idx]
        issues_here: list[ParseIssue] = []

        declared_match = _LEADING_NO.match(line)
        declared_no = int(declared_match.group(1)) if declared_match else None

        tool_spec = match_tool(line)
        if tool_spec is None:
            name_match = _TOOL_FIELD_RE.search(line)
            unknown = name_match.group(1).strip() if name_match else "（未写出工具名称）"
            known = sorted({spec.name for spec in TOOL_REGISTRY.values()})
            issues_here.append(
                ParseIssue(
                    code=BusinessCode.E_STEP_PARSE,
                    line_no=line_no,
                    field_name="工具名称",
                    message=(
                        f"第 {line_no} 行出现未知工具名：{unknown!r}；"
                        f"已知工具：{', '.join(known)}"
                    ),
                    raw_line=line.strip(),
                )
            )

        cycles_match = _CYCLES_RE.search(line) or _CYCLES_LOOSE_RE.search(line)
        cycles: Optional[int] = None
        if cycles_match:
            cycles = int(cycles_match.group(1))
            if cycles <= 0:
                issues_here.append(
                    ParseIssue(
                        code=BusinessCode.E_STEP_PARSE,
                        line_no=line_no,
                        field_name="循环次数",
                        message=f"第 {line_no} 行循环次数必须为正整数，实际为 {cycles}",
                        raw_line=line.strip(),
                    )
                )
                cycles = None
        else:
            issues_here.append(
                ParseIssue(
                    code=BusinessCode.E_STEP_PARSE,
                    line_no=line_no,
                    field_name="循环次数",
                    message=f"第 {line_no} 行缺少循环次数字段（期望形如“循环次数：4”或“循环 4 次”）",
                    raw_line=line.strip(),
                )
            )

        stroke_match = _STROKE_RE.search(line)
        stroke_mm: Optional[float] = None
        if stroke_match:
            stroke_mm = float(stroke_match.group(1))
            if stroke_mm <= 0:
                issues_here.append(
                    ParseIssue(
                        code=BusinessCode.E_STEP_PARSE,
                        line_no=line_no,
                        field_name="单次行程",
                        message=f"第 {line_no} 行单次行程必须为正数，实际为 {stroke_mm}",
                        raw_line=line.strip(),
                    )
                )
                stroke_mm = None
        else:
            issues_here.append(
                ParseIssue(
                    code=BusinessCode.E_STEP_PARSE,
                    line_no=line_no,
                    field_name="单次行程",
                    message=f"第 {line_no} 行缺少单次行程字段（期望形如“单次行程：48 mm”）",
                    raw_line=line.strip(),
                )
            )

        result.issues.extend(i.to_dict() for i in issues_here)

        # 只有关键字段齐全且工具已知才进入步骤表（错误行不产生半成品步骤）
        if tool_spec is None or cycles is None or stroke_mm is None:
            continue

        action_match = _ACTION_RE.search(line)
        verb = action_match.group(1).strip() if action_match else line.strip()
        part_match = _PART_RE.search(line)
        part_text = part_match.group(1).strip() if part_match else ""

        fallback_dir = tool_spec.default_direction
        for keyword, vec in ACTION_DEFAULT_DIRECTION.items():
            if keyword in verb or keyword in line:
                fallback_dir = vec
                break
        direction_w, direction_label = parse_direction(line, fallback_dir)
        anchor, anchor_source = _extract_anchor(part_text, line)
        f_stroke = frames_per_stroke(stroke_mm)
        expected = expected_frame_count(cycles, stroke_mm)

        result.steps.append(
            Step(
                step_no=order,
                declared_no=declared_no,
                line_no=line_no,
                raw_text=line.strip(),
                verb=verb,
                tool_id=tool_spec.tool_id,
                tool_name=tool_spec.name,
                part_text=part_text,
                anchor=anchor,
                anchor_source=anchor_source,
                direction_w=direction_w,
                direction_label=direction_label,
                cycles=cycles,
                stroke_mm=stroke_mm,
                frames_per_stroke=f_stroke,
                expected_frames=expected,
            )
        )
    return result


def parse_text_file(path: str) -> ParseResult:
    with open(path, "r", encoding="utf-8") as handle:
        return parse_process_text(handle.read())
