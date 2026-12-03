from types import SimpleNamespace

from woodcraft.coverage import coverage_from_index
from woodcraft.metadata import validate_index


def _steps(n):
    return [SimpleNamespace(step_no=i, tool_id=f"t{i}", tool_name=f"工具{i}") for i in range(1, n + 1)]


def _rows(blocks):
    rows = []
    idx = 0
    for step_no, count in blocks:
        for _ in range(count):
            rows.append({"frame_index": idx, "frame_no": idx + 1, "step_no": step_no})
            idx += 1
    return rows


def test_all_covered_in_order():
    report = coverage_from_index(_rows([(1, 4), (2, 6)]), _steps(2))
    assert report["ok"] is True
    assert report["missing_steps"] == []
    assert report["out_of_order_steps"] == []
    assert [i["status"] for i in report["items"]] == ["covered", "covered"]


def test_missing_middle_step():
    # 步骤表 1..5，视频只有 1,2,4,5 的连续区间
    report = coverage_from_index(_rows([(1, 3), (2, 3), (4, 3), (5, 3)]), _steps(5))
    assert report["missing_steps"] == [3]
    assert report["out_of_order_steps"] == []
    item3 = next(i for i in report["items"] if i["step_no"] == 3)
    assert item3["status"] == "missing" and item3["frame_count"] == 0


def test_swapped_pair_reports_both_numbers():
    report = coverage_from_index(_rows([(1, 4), (3, 4), (2, 4), (4, 4)]), _steps(4))
    assert report["actual_interval_order"] == [1, 3, 2, 4]
    assert report["out_of_order_steps"] == [2, 3]
    statuses = {i["step_no"]: i["status"] for i in report["items"]}
    assert statuses[2] == "out_of_order" and statuses[3] == "out_of_order"
    assert statuses[1] == "covered" and statuses[4] == "covered"


def test_unattributed_frame_and_meta_gap():
    rows = _rows([(1, 3), (2, 3)])
    rows[1]["step_no"] = None
    gaps = validate_index(rows, n_frames=6, valid_step_nos=[1, 2])
    assert any(g.frame_no == 2 for g in gaps)
    # 缺少整行的帧也应报告
    gaps2 = validate_index(_rows([(1, 2)]), n_frames=6, valid_step_nos=[1, 2])
    assert {g.frame_no for g in gaps2} >= {3, 4, 5, 6}
