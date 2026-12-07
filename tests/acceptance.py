"""验收脚本：以生成器内嵌真值核对分频带指标与归因结论。

用法: python tests/acceptance.py
"""
from __future__ import annotations

import hashlib
import json
import shutil
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tunnel_check import db as db_mod
from tunnel_check import report as report_mod
from tunnel_check.config import Config
from tunnel_check.generator import generate
from tunnel_check.pipeline import run_evaluation

OUT = Path(__file__).resolve().parent.parent / "acceptance_out"
CHECKS = []


def check(name: str, ok: bool, detail: str = ""):
    CHECKS.append((name, ok, detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f"  {detail}" if detail else ""))


def dir_digest(path: Path) -> str:
    h = hashlib.sha256()
    for f in sorted(path.rglob("*")):
        if f.is_file():
            h.update(f.name.encode())
            h.update(f.read_bytes())
    return h.hexdigest()


def evaluate(samples: Path, db: Path, shift="S1", time="2026-12-08T06:00:00"):
    result = run_evaluation(samples, db, shift, time)
    conn = db_mod.connect(db)
    run_data = db_mod.load_run(conn, result["run_id"])
    conn.close()
    return result, run_data


def main() -> int:
    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir(parents=True)
    cfg = Config()

    # 1. 生成可复现性
    gen_a, gen_b = OUT / "gen_a", OUT / "gen_b"
    generate(gen_a, cfg)
    generate(gen_b, cfg)
    check("生成器同种子逐文件可复现", dir_digest(gen_a) == dir_digest(gen_b))

    # 2. 默认场景归因核对
    db_path = OUT / "results.db"
    result, run_data = evaluate(gen_a, db_path)
    attrs = result["attributions"]
    expect = {
        "T01": "NORMAL", "T11": "NORMAL", "T12": "NORMAL",
        "T02": "DEVICE_FAULT", "T08": "DEVICE_FAULT",
        "T03": "DEVICE_FAULT",
        "T04": "ENV_INTERFERENCE", "T06": "ENV_INTERFERENCE",
        "T05": "DEVICE_FAULT",
        "T07": "ENV_INTERFERENCE",
        "T09": "COMMON_MODE", "T10": "COMMON_MODE",
    }
    bad = [t for t, want in expect.items() if attrs[t]["conclusion"] != want]
    check("默认场景 12 台终端归因与真值一致", not bad,
          "异常: " + ",".join(f"{t}={attrs[t]['conclusion']}" for t in bad))

    # 3. 指标与真值核对（凹陷频带 / 削波占比 / 气动宽频）
    res = result["results"]
    truth = json.loads((gen_a / "truth.json").read_text(encoding="utf-8"))
    t02_band = truth["T02"]["fault_detail"][0]["band"]
    depth = res["T02"]["resp_before_db"][t02_band] - res["T02"]["resp_median_db"]
    check("仅凹陷终端对应频带深度越限", depth < -cfg.notch_depth_db,
          f"band{t02_band} 深度 {depth:.1f}dB")
    check("仅凹陷终端补偿后仍有残余凹陷", t02_band in res["T02"]["notch_bands"],
          f"notch_bands={res['T02']['notch_bands']}")
    check("仅削波终端触顶占比越限",
          res["T03"]["clip_ratio_total"] > cfg.clip_ratio_max,
          f"clip={res['T03']['clip_ratio_total']}")
    check("仅削波终端 THD 越限",
          max(r["thd"] for r in res["T03"]["band_rows"]) > cfg.thd_max)
    check("气动噪声终端宽频瞬时检出", res["T04"]["aero"]["wideband"])
    check("正常终端无越限频带",
          all(not r["exceed_flags"] for r in res["T01"]["band_rows"]))
    check("时延定位准确且未降级",
          all(res[t]["lag_deviation"] == 0 and not res[t]["degraded"] for t in expect))

    # 4. 三类纯故障样本归因分支
    pure_cases = {
        "pure_notch": ([{"type": "notch", "band": 2, "depth": 0.92}], "DEVICE_FAULT"),
        "pure_clip": ([{"type": "clip", "level": 0.30}], "DEVICE_FAULT"),
        "pure_aero": ([{"type": "aero"}], "ENV_INTERFERENCE"),
    }
    for name, (faults, want) in pure_cases.items():
        scenario = [{"terminal_id": "P01", "position_m": 100.0,
                     "line_length_m": 150.0, "faults": faults},
                    {"terminal_id": "P02", "position_m": 300.0,
                     "line_length_m": 350.0, "faults": []}]
        sdir = OUT / name
        generate(sdir, cfg, scenario=scenario)
        pure_res, _ = evaluate(sdir, OUT / f"{name}.db", shift=name,
                               time="2026-12-08T06:00:00")
        got = pure_res["attributions"]["P01"]["conclusion"]
        check(f"纯{name.split('_')[1]}样本归因={want}", got == want, f"got={got}")
        check(f"纯{name.split('_')[1]}场景正常终端不误报",
              pure_res["attributions"]["P02"]["conclusion"] == "NORMAL")

    # 5. 不可评估标记不中断其余终端
    bad_dir = OUT / "bad_samples"
    shutil.copytree(gen_a, bad_dir)
    (bad_dir / "capture_T01.npz").unlink()
    blob = np.load(bad_dir / "capture_T03.npz")
    np.savez(bad_dir / "capture_T03.npz", data=np.asarray(blob["data"])[:1000],
             sample_rate=int(blob["sample_rate"]))
    blob = np.load(bad_dir / "capture_T05.npz")
    np.savez(bad_dir / "capture_T05.npz", data=np.asarray(blob["data"]), sample_rate=8000)
    bad_res, _ = evaluate(bad_dir, OUT / "bad.db", shift="SBAD", time="2026-12-08T07:00:00")
    codes = {t: bad_res["results"][t].get("reason_code") for t in ("T01", "T03", "T05")}
    check("缺失回采标记 MISSING_CAPTURE", codes["T01"] == "MISSING_CAPTURE")
    check("长度过短标记 CAPTURE_TOO_SHORT", codes["T03"] == "CAPTURE_TOO_SHORT")
    check("采样率不符标记 SAMPLE_RATE_MISMATCH", codes["T05"] == "SAMPLE_RATE_MISMATCH")
    check("其余终端评估不中断",
          bad_res["results"]["T02"]["status"] == "ok"
          and bad_res["attributions"]["T02"]["conclusion"] == "DEVICE_FAULT")

    # 6. 时延偏差超半帧降级
    late_dir = OUT / "late_samples"
    scenario = [{"terminal_id": "L01", "position_m": 100.0,
                 "line_length_m": 150.0, "faults": []}]
    generate(late_dir, cfg, scenario=scenario)
    man = json.loads((late_dir / "terminals.json").read_text(encoding="utf-8"))
    man["terminals"][0]["nominal_delay_samples"] += cfg.frame_length
    (late_dir / "terminals.json").write_text(
        json.dumps(man, ensure_ascii=False, indent=2), encoding="utf-8")
    late_res, _ = evaluate(late_dir, OUT / "late.db", shift="SLATE",
                           time="2026-12-08T08:00:00")
    check("时延偏差超半帧终端降级标记", late_res["results"]["L01"]["degraded"])

    # 7. 同配置重跑报告逐字段一致 + 历史追加
    result2, run_data2 = evaluate(gen_a, db_path, shift="S1", time="2026-12-08T06:00:00")
    rep1 = report_mod.build_report(run_data, result["config"])
    rep2 = report_mod.build_report(run_data2, result2["config"])
    check("同配置同班次重跑报告逐字段一致", rep1 == rep2)
    rev1 = report_mod.build_review_list(run_data)
    rev2 = report_mod.build_review_list(run_data2)
    check("同配置重跑待复核清单一致", rev1 == rev2)
    conn = db_mod.connect(db_path)
    n_runs = conn.execute("SELECT COUNT(*) FROM runs").fetchone()[0]
    hist = db_mod.history(conn, "T02")
    conn.close()
    check("重复评估按班次追加记录", n_runs == 2 and len(hist["attribution"]) == 2)
    check("输入摘要未变化时 changed 标记为 0",
          all(s.get("changed_since_prev") == 0 for s in result2["statuses"]))

    failed = [c for c in CHECKS if not c[1]]
    print(f"\n共 {len(CHECKS)} 项检查，通过 {len(CHECKS) - len(failed)}，失败 {len(failed)}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
