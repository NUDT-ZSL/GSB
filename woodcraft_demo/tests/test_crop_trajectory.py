from woodcraft.calibration import PlaneConstraint
from woodcraft.model import Step
from woodcraft.trajectories import build_step_trajectory


def _plane():
    return PlaneConstraint(
        quad_px=[[100.0, 100.0], [500.0, 100.0], [500.0, 400.0], [100.0, 400.0]],
        board_mm=(400.0, 300.0, 18.0),
        ax_px_per_mm=(1.0, 0.0),
        ay_px_per_mm=(0.0, 1.0),
    )


def _step(stroke_mm):
    return Step(
        step_no=1, declared_no=1, line_no=1, raw_text="", verb="刨削找平",
        tool_id="hand_plane", tool_name="木工刨", part_text="板面全长",
        anchor=(0.1, 0.5), anchor_source="text", direction_w=(1.0, 0.0, 0.0),
        direction_label="+X", cycles=1, stroke_mm=stroke_mm,
        frames_per_stroke=8, expected_frames=16,
    )


def test_stroke_within_range_not_cropped():
    traj = build_step_trajectory(_step(300.0), _plane())
    # start = (140, 250); 到 x=500 边界 360px，内缩 8 -> 可用 352；请求 300
    assert traj.crop_px == 0.0
    assert abs(traj.stroke_effective_px - 300.0) < 1e-6
    out_end = traj.step.frames_per_stroke - 1
    assert abs(traj.keyframes[out_end, 0] - 440.0) < 1e-6


def test_overlong_stroke_is_clipped_and_recorded():
    traj = build_step_trajectory(_step(400.0), _plane())
    # 请求 400px；可用上限 352px；裁剪 48px；末帧端点落在 x=492（边界内缩 8）
    assert traj.crop_record["clipped"] is True
    assert abs(traj.crop_px - 48.0) < 1e-6
    assert abs(traj.stroke_effective_px - 352.0) < 1e-6
    out_end = traj.step.frames_per_stroke - 1
    assert abs(traj.keyframes[out_end, 0] - 492.0) < 1e-6
    assert traj.frame_count == 16  # 帧数仍由循环/行程采样公式决定
