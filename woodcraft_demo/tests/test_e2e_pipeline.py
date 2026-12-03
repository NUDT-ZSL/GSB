import hashlib
import os

import numpy as np

from woodcraft.generator import generate_sample
from woodcraft.pipeline import run_pipeline


def _frame_hashes(frames_dir):
    result = {}
    for name in sorted(os.listdir(frames_dir)):
        if name.endswith(".png"):
            path = os.path.join(frames_dir, name)
            result[name] = hashlib.sha256(open(path, "rb").read()).hexdigest()
    return result


def test_full_pipeline_and_determinism(tmp_path):
    sample = tmp_path / "sample"
    truth = generate_sample(20260204, str(sample), force_core=True)
    out_a = tmp_path / "run_a"
    out_b = tmp_path / "run_b"

    report_a = run_pipeline(sample_dir=str(sample), seed=20260204, out_dir=str(out_a))
    assert report_a["status"] == "ok", report_a
    total = truth["total_frames"]
    assert report_a["total_frames"] == total
    assert len(os.listdir(out_a / "frames")) == total

    assert report_a["coverage"]["ok"] is True
    assert report_a["coverage"]["missing_steps"] == []
    assert report_a["coverage"]["out_of_order_steps"] == []
    assert all(not s["drift"] for s in report_a["evaluation"]["per_step"])

    # 偏差对照生成器真值（宽松 CV 界）
    import csv
    rows = list(csv.DictReader(open(report_a["artifacts"]["deviation_curve_csv"], encoding="utf-8")))
    truth_ref = {}
    for step in truth["steps"]:
        for local, kf in enumerate(step["keyframes"]):
            truth_ref[step["frame_start"] + local] = kf
    max_vs_truth = 0.0
    for row in rows:
        f = int(row["frame_index"])
        ref = truth_ref[f]
        max_vs_truth = max(max_vs_truth, float(np.hypot(float(row["obs_x"]) - ref[0],
                                                        float(row["obs_y"]) - ref[1])))
    assert max_vs_truth < 12.0, max_vs_truth

    # 同配置第二次运行：帧像素与潜变量逐值一致
    report_b = run_pipeline(sample_dir=str(sample), seed=20260204, out_dir=str(out_b))
    assert report_b["status"] == "ok"
    assert _frame_hashes(out_a / "frames") == _frame_hashes(out_b / "frames")

    for step in truth["steps"]:
        za = np.load(out_a / "latents" / f"step_{step['step_no']:02d}_latent.npz")
        zb = np.load(out_b / "latents" / f"step_{step['step_no']:02d}_latent.npz")
        assert np.array_equal(za["z_seq"], zb["z_seq"])
        assert np.array_equal(za["residual"], zb["residual"])


def test_parse_error_writes_no_db(tmp_path):
    from woodcraft.scenarios import BAD_UNKNOWN_TOOL_TEXT
    text_path = tmp_path / "bad.txt"
    text_path.write_text(BAD_UNKNOWN_TOOL_TEXT, encoding="utf-8")
    sample = tmp_path / "sample"
    generate_sample(42, str(sample), force_core=True)
    db_path = tmp_path / "should_not_exist.db"
    report = run_pipeline(
        text_path=str(text_path),
        workpiece_image=str(sample / "workpiece.png"),
        tool_dir=str(sample / "tools"),
        seed=1, out_dir=str(tmp_path / "bad_run"), db_path=str(db_path),
    )
    assert report["status"] == "parse_error"
    assert report["code"] == "E_STEP_PARSE"
    assert not db_path.exists()
