from woodcraft.config import BusinessCode
from woodcraft.parser import expected_frame_count, frames_per_stroke, parse_direction, parse_process_text
from woodcraft.scenarios import BAD_MISSING_CYCLES_TEXT, BAD_UNKNOWN_TOOL_TEXT


def test_frame_formula():
    assert frames_per_stroke(10) == 8          # max(8, ceil(10/6)=2)
    assert frames_per_stroke(48) == 8          # ceil(8)=8
    assert frames_per_stroke(49) == 9
    assert expected_frame_count(4, 48) == 4 * 2 * 8 == 64


def test_direction_parsing_forms():
    vec, label = parse_direction("主方向：沿 +X 轴；循环 2 次", (1, 0, 0))
    assert vec == (1.0, 0.0, 0.0) and label == "+X"
    vec, label = parse_direction("主方向：沿 -Y 轴", (1, 0, 0))
    assert vec == (0.0, -1.0, 0.0) and label == "-Y"
    vec, label = parse_direction("主方向：斜向 (0.7071, 0.7071, 0)", (1, 0, 0))
    assert abs(vec[0] - 0.7071) < 1e-3 and abs(vec[1] - 0.7071) < 1e-3
    assert abs(sum(v * v for v in vec) - 1.0) < 1e-9


def test_generated_style_text_parses():
    text = (
        "工件：实木木板，长 240 mm，宽 120 mm，厚 18 mm。\n"
        "1. 动作：榫眼开凿；工具：榫凿；部位：左端榫眼（锚点 s=0.10,t=0.50）；"
        "主方向：沿 +X 轴；循环次数：4；单次行程：48 mm。\n"
        "2. 动作：打磨收光；工具：砂纸；部位：板面（锚点 s=0.5,t=0.5）；"
        "主方向：斜向 (1,0,0)；循环次数：3；单次行程：60 mm。\n"
    )
    result = parse_process_text(text)
    assert result.ok, result.issues
    assert [s.step_no for s in result.steps] == [1, 2]
    assert result.steps[0].tool_id == "mortise_chisel"
    assert result.steps[1].tool_id == "sanding_block"  # 别名“砂纸”
    assert result.steps[0].expected_frames == 64
    assert result.workpiece.length_mm == 240
    assert result.steps[0].anchor == (0.10, 0.50)


def test_unknown_tool_reports_line_and_field():
    result = parse_process_text(BAD_UNKNOWN_TOOL_TEXT)
    codes = [(i["code"], i["line_no"], i["field"]) for i in result.issues]
    assert (BusinessCode.E_STEP_PARSE, 6, "工具名称") in codes
    assert all(step.line_no != 6 for step in result.steps)  # 错误行不产生步骤
    assert [step.step_no for step in result.steps] == [1, 2]


def test_missing_cycles_reports_line_and_field():
    result = parse_process_text(BAD_MISSING_CYCLES_TEXT)
    codes = [(i["code"], i["line_no"], i["field"]) for i in result.issues]
    assert (BusinessCode.E_STEP_PARSE, 4, "循环次数") in codes
