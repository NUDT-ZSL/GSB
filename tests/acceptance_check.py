#!/usr/bin/env python3
"""端到端验收脚本（仅标准库）。

覆盖验收口径：
1. 互斥样本 -> condition_mutex 归因且定位边；
2. 复位吞没样本 -> reset_swallow 归因且带 fire/reset 步证据；
3. 手工条件图 -> 最短路径长度=3 且序列 [M1,M2,M_T]，逐条件复核通过；
4. 生成样本 -> 动画三类错序逐事件定位、停机边界与纯缺失前置归因；
5. 局部调整增量 -> 覆盖集合正确、与调整后全量逐项相同；
6. 固定种子生成与记录重复运行字节一致；
7. 装载错误四类业务码带编号定位并拒绝推演。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from puzzle_kernel.records import compare_records  # noqa: E402

PY = sys.executable
ENV = dict(os.environ)
ENV["PYTHONPATH"] = str(ROOT) + (":" + ENV.get("PYTHONPATH", "") if ENV.get("PYTHONPATH") else "")

REC_DIR = ROOT / "records" / "acceptance"
REC_DIR.mkdir(parents=True, exist_ok=True)

FAILURES: list[str] = []
CHECKS = 0


def check(condition: bool, label: str, detail: str = "") -> None:
    global CHECKS
    CHECKS += 1
    if not condition:
        FAILURES.append(f"[FAIL] {label}" + (f" :: {detail}" if detail else ""))
        print(f"  ✗ {label} {detail}")
    else:
        print(f"  ✓ {label}")


def run_cli(*args: str, expect_rc: int = 0) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        [PY, "-m", "puzzle_kernel.cli", *args],
        cwd=str(ROOT), env=ENV, capture_output=True, text=True,
    )
    if proc.returncode != expect_rc:
        print("    CLI:", " ".join(args))
        print("    rc=", proc.returncode, "expected=", expect_rc)
        print("    stdout:", proc.stdout[:1200])
        print("    stderr:", proc.stderr[:1200])
    return proc


def load_json(path: Path) -> dict:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def finding_sig(diagnosis: dict, clue: str) -> list[tuple[str, str]]:
    return sorted((f["category"], f["edge_id"]) for f in diagnosis[clue]["findings"])


def main() -> int:
    print("=" * 72)
    print("密室推演内核 · 验收脚本")
    print("=" * 72)

    # ---- 0. 命令入口 ----
    print("\n[0] 本地命令入口")
    wrapper = subprocess.run(
        ["bash", str(ROOT / "bin" / "puzzle-sim"), "--version"],
        cwd=str(ROOT), capture_output=True, text=True,
    )
    check(wrapper.returncode == 0 and "puzzle-kernel" in wrapper.stdout,
          "bin/puzzle-sim 入口可执行并输出版本", wrapper.stdout + wrapper.stderr)

    # ---- 1. 确定性生成器 ----
    print("\n[1] 固定种子样本生成")
    gen = run_cli("generate", "--out", "samples/generated", "--seed", "20261203")
    check(gen.returncode == 0, "生成器退出码 0", gen.stderr)
    gen_dir = ROOT / "samples" / "generated"
    for name in ("mechanisms.json", "clues.json", "events.json", "scenes.json", "adjustments.json", "manifest.json"):
        check((gen_dir / name).exists(), f"生成文件存在 {name}")
    manifest = load_json(gen_dir / "manifest.json")
    check(manifest["seed"] == 20261203, "manifest 记录固定种子")

    # 种子复现：生成到两个临时目录，逐文件字节一致
    with tempfile.TemporaryDirectory() as tmp:
        g1 = Path(tmp) / "g1"
        g2 = Path(tmp) / "g2"
        r1 = run_cli("generate", "--out", str(g1), "--seed", "20261203")
        r2 = run_cli("generate", "--out", str(g2), "--seed", "20261203")
        same = r1.returncode == 0 and r2.returncode == 0
        if same:
            for name in ("mechanisms.json", "clues.json", "events.json", "scenes.json", "adjustments.json"):
                if (g1 / name).read_bytes() != (g2 / name).read_bytes():
                    same = False
                    break
        check(same, "同种子两次生成逐字节相同")

    # ---- 2. 装载一致性检查（含错误码负样本） ----
    print("\n[2] 装载一致性检查与业务错误码")
    for sample in ("generated", "hand_graph", "mutex", "reset_swallow"):
        proc = run_cli("check", "--sample", f"samples/{sample}")
        check(proc.returncode == 0, f"样本 {sample} 装载通过")

    bad = run_cli("check", "--sample", "samples/bad_all", expect_rc=2)
    check(bad.returncode == 2, "bad_all 被拒绝推演（退出码 2）")
    try:
        bad_report = json.loads(bad.stdout)
        codes = {e["code"] for e in bad_report["errors"]}
        for required in ("E_DUP_MECHANISM", "E_MECH_DANGLING_DEP", "E_CLUE_CYCLE",
                         "E_EVENT_UNREGISTERED_SCENE", "E_EVENT_UNREGISTERED_OBJECT"):
            check(required in codes, f"返回业务错误码 {required}", f"codes={sorted(codes)}")
        dup = next(e for e in bad_report["errors"] if e["code"] == "E_DUP_MECHANISM")
        check(dup["locator"].get("mechanism_id") == "M01", "重复机关错误定位到机关编号 M01")
        cyc = next(e for e in bad_report["errors"] if e["code"] == "E_CLUE_CYCLE")
        check({"C_A", "C_B"} <= set(cyc["locator"].get("cycle", [])), "线索成环错误定位到环上线索 C_A/C_B",
              json.dumps(cyc["locator"], ensure_ascii=False))
        dang = next(e for e in bad_report["errors"] if e["code"] == "E_MECH_DANGLING_DEP")
        check(dang["locator"].get("mechanism_id") == "M02" and dang["locator"].get("missing") == "M99",
              "悬空依赖定位到 M02 -> M99")
        evobj = next(e for e in bad_report["errors"] if e["code"] == "E_EVENT_UNREGISTERED_OBJECT")
        check(evobj["locator"].get("object_id") == "ghost_object", "事件未登记对象定位到 ghost_object")
    except json.JSONDecodeError:
        check(False, "bad_all 输出为 JSON 错误报告", bad.stdout[:500])

    # ---- 3. 互斥样本归因 ----
    print("\n[3] 互斥样本归因分类")
    mutex_rec_path = REC_DIR / "mutex.json"
    proc = run_cli("full", "--sample", "samples/mutex", "--out", str(mutex_rec_path), "--quiet")
    check(proc.returncode == 0, "mutex 全量推演成功", proc.stderr)
    mutex_rec = load_json(mutex_rec_path)
    md = mutex_rec["diagnosis"]["C_GATE"]
    check(md["reachable"] is False, "C_GATE 不可达")
    mcats = set(md["categories"])
    check({"condition_mutex", "missing_prereq"} <= mcats, "互斥样本同时给出条件互斥与缺失前置归因", str(mcats))
    sig = finding_sig(mutex_rec["diagnosis"], "C_GATE")
    check(("condition_mutex", "M02::trigger::root.all[1]") in sig,
          "互斥归因绑定边 M02::trigger::root.all[1]（M02 要求 M01 未触发）", str(sig))
    check(("missing_prereq", "M03::trigger::root.all[1]") in sig,
          "缺失前置归因绑定边 M03::trigger::root.all[1]（M03 依赖 M02 活跃）", str(sig))
    mutex_finding = next(f for f in md["findings"] if f["category"] == "condition_mutex")
    check(mutex_finding["evidence"].get("rival_fire_step") == 1, "互斥证据含胜方 M01 触发步 1")
    check(mutex_rec["simulation"]["halt"]["halt_step"] == 1, "mutex 停机步=1")
    check(mutex_rec["simulation"]["halt"]["stable_untriggered"] == ["M02", "M03"],
          "mutex 稳定未触发集合=[M02,M03]", str(mutex_rec["simulation"]["halt"]["stable_untriggered"]))
    m1_fire = [m for m in mutex_rec["simulation"]["migrations"] if m["mech"] == "M01" and m["action"] == "fire"]
    m2_fire = [m for m in mutex_rec["simulation"]["migrations"] if m["mech"] == "M02" and m["action"] == "fire"]
    check(len(m1_fire) == 1 and not m2_fire, "升序 tie-break：M01 先迁移触发，M02 条件被打破未触发")

    # ---- 4. 复位吞没样本归因 ----
    print("\n[4] 复位吞没样本归因分类")
    rs_path = REC_DIR / "reset_swallow.json"
    proc = run_cli("full", "--sample", "samples/reset_swallow", "--out", str(rs_path), "--quiet")
    check(proc.returncode == 0, "reset_swallow 全量推演成功", proc.stderr)
    rs = load_json(rs_path)
    rd = rs["diagnosis"]["C_LAMP"]
    check(rd["reachable"] is False, "C_LAMP 不可达")
    check(rd["categories"] == ["reset_swallow"], "复位吞没样本唯一归因为 reset_swallow", str(rd["categories"]))
    check(("reset_swallow", "M02::trigger::root.all[1]") in finding_sig(rs["diagnosis"], "C_LAMP"),
          "吞没归因绑定边 M02::trigger::root.all[1]（M02->M01 活跃态）")
    sw = next(f for f in rd["findings"] if f["category"] == "reset_swallow")
    ev = sw["evidence"]
    check(ev["source_fire_step"] == 1 and ev["source_reset_step"] == 2,
          "吞没证据：M01 第1步触发、第2步复位", json.dumps(ev, ensure_ascii=False))
    check(rs["simulation"]["halt"]["halt_step"] == 2, "reset_swallow 停机步=2")
    check(rs["simulation"]["halt"]["stable_untriggered"] == ["M02"], "稳定未触发=[M02]")
    check(rs["simulation"]["halt"]["stable_reset"] == ["M01"], "稳定复位集合=[M01]")

    # ---- 5. 手工条件图最短路径 ----
    print("\n[5] 手工条件图最短路径长度")
    hg_path = REC_DIR / "hand_graph.json"
    proc = run_cli("full", "--sample", "samples/hand_graph", "--out", str(hg_path), "--quiet")
    check(proc.returncode == 0, "hand_graph 全量推演成功", proc.stderr)
    hg = load_json(hg_path)
    ct = hg["clue_paths"]["C_TARGET"]
    check(ct["reachable"] is True, "C_TARGET 可达")
    check(ct["path_length_mech"] == 3, "最短路径机关动作数=3", str(ct["path_length_mech"]))
    check(ct["mechanism_sequence"] == ["M1", "M2", "M_T"],
          "最短路径序列=[M1,M2,M_T]（短链优于 M3->M4->M5 长链）", str(ct["mechanism_sequence"]))
    check(ct["verified"] is True and not ct["verify_errors"], "路径每步前置在对应时刻成立（复核通过）",
          str(ct["verify_errors"]))
    cf = hg["clue_paths"]["C_FINAL"]
    check(cf["reachable"] and cf["mechanism_sequence"] == ["M1", "M2", "M_T"],
          "前置线索链 C_FINAL->C_TARGET 路径长度一致")
    keys = [n["key"] for n in cf["path"]]
    check(keys.index("clue:C_TARGET") < keys.index("clue:C_FINAL"), "C_TARGET 先于 C_FINAL 解锁")
    step2_fires = [m["mech"] for m in hg["simulation"]["migrations"]
                   if m["step"] == 2 and m["action"] == "fire"]
    check(step2_fires == ["M1", "M2", "M3", "M4", "M5", "M_T"],
          "同刻满足条件按机关编号升序依次迁移", str(step2_fires))

    # ---- 6. 生成工程：状态/归因/动画/停机边界 ----
    print("\n[6] 固定种子生成工程综合核验")
    base_path = REC_DIR / "generated_base.json"
    proc = run_cli("full", "--sample", "samples/generated", "--out", str(base_path), "--quiet")
    check(proc.returncode == 0, "generated 全量推演成功", proc.stderr)
    gen_rec = load_json(base_path)
    sim = gen_rec["simulation"]
    anchors = manifest["anchors"]

    valid_states = {"untriggered", "triggered", "held", "reset"}
    table_ok = all(set(row) <= valid_states and len(row) == 9 for row in sim["state_table"].values())
    check(table_ok, "每个机关在 0..8 共 9 个逻辑时刻均给出四态之一")
    check(sim["halt"]["halt_step"] == anchors["halt_step"] == 5, "停机步号=5")
    check(sim["halt"]["stable_untriggered"] == anchors["stable_untriggered"],
          "稳定机关集合与设计一致", str(sim["halt"]["stable_untriggered"]))

    master = gen_rec["diagnosis"]["C_MASTER"]
    check(master["reachable"] is False, "关键总线索 C_MASTER 在错误顺序下不可达")
    mcats = set(master["categories"])
    check({"missing_prereq", "condition_mutex", "reset_swallow"} <= mcats,
          "C_MASTER 同时列出三类阻断原因", str(mcats))
    msig = finding_sig(gen_rec["diagnosis"], "C_MASTER")
    check(("reset_swallow", anchors["swallow_edge"]) in msig,
          "C_MASTER 归因含复位吞没边 M05->M01", str(msig))
    check(("condition_mutex", anchors["mutex_edge"]) in msig,
          "C_MASTER 归因含条件互斥边 M03->M02", str(msig))
    for f in master["findings"]:
        check(f["edge_id"] in {e["edge_id"] for e in master["cone_edges"]},
              f"归因 {f['edge_id']} 与依赖图边逐一对应")

    ghost = gen_rec["diagnosis"]["C_GHOST_CLUE"]
    check(ghost["reachable"] is False, "幽灵链线索 C_GHOST_CLUE 不可达")
    check(bool(ghost["findings"]) and all(f["category"] == "missing_prereq" for f in ghost["findings"]),
          "稳定停机纯缺失链全部归因为缺失前置，不误报复位吞没",
          str([(f["category"], f["edge_id"]) for f in ghost["findings"]]))
    check(ghost["halt_boundary"]["halt_step"] == 5 and set(["M07", "M08"]) <= set(ghost["halt_boundary"]["stable_untriggered"]),
          "停机边界写入停机步号与稳定机关集合")

    for cid, rep in gen_rec["clue_paths"].items():
        if rep["reachable"]:
            check(rep["verified"], f"可达线索 {cid} 路径复核通过", str(rep["verify_errors"]))

    anim = gen_rec["animation"]
    code_mechs = {}
    for e in anim["errors"]:
        code_mechs.setdefault(e["code"], []).append(e)
    before = code_mechs.get("ANIM_BEFORE_TRIGGER", [])
    check(any(e["mech"] == "M02" and e["actual_step"] == 3 and e["expected_step"] == 4 for e in before),
          "动画先于触发：M02 动画第3步 vs 触发第4步")
    conv = code_mechs.get("ANIM_RESET_NOT_CONVERGED", [])
    check(any(e["mech"] == "M01" and e.get("reset_step") == 5 for e in conv),
          "复位后未收束：M01 第5步复位而灯光段播放至第6步后（循环）")
    conflict = code_mechs.get("ANIM_MULTI_SEGMENT_CONFLICT", [])
    check(any(e["mech"] == "M06" and e.get("times") == [5, 6] for e in conflict),
          "多段动画冲突：M06 两段触发动画锚定 [5,6] 时刻", str([(e["mech"], e.get("times")) for e in conflict]))
    alignment_ok = True
    detail = []
    for c in anim["checks"]:
        if c.get("role") == "activate" and c.get("resolved") is not None and c["status"] == "ok":
            if c["actual_step"] != c["expected_step"]:
                alignment_ok = False
                detail.append((c["mech"], c["segment_id"], c["actual_step"], c["expected_step"]))
    check(alignment_ok, "所有对齐型触发动画逐事件与机关迁移时刻一致", str(detail))
    order_steps = [(o["step"], o["mech"], o["segment_id"]) for o in anim["order"]]
    check(order_steps == sorted(order_steps, key=lambda x: (x[0], x[1], x[2])), "动画触发先后序列按时刻确定性排序")
    check(any(o["mech"] == "M01" and o["segment_id"] == "A_M01_ON" and o["step"] == 2 for o in anim["order"]),
          "动画先后序列包含 M01 第2步触发动画")

    # ---- 7. 局部调整增量 vs 全量 ----
    print("\n[7] 局部调整增量重推与全量一致性")
    inc_path = REC_DIR / "incremental.json"
    patched_dir = ROOT / "records" / "acceptance_patched_sample"
    inc_proc = run_cli(
        "incremental", "--sample", "samples/generated",
        "--base", str(base_path),
        "--adjustments", "samples/generated/adjustments.json",
        "--out", str(inc_path), "--patched-out", str(patched_dir),
    )
    check(inc_proc.returncode == 0, "incremental 命令退出码 0", inc_proc.stderr + inc_proc.stdout[-800:])
    inc_rec = load_json(inc_path)
    inc_block = inc_rec["incremental"]
    check(inc_block["verification"]["consistent"] is True and inc_block["verification"]["diff_count"] == 0,
          "增量局部重推与合并核验均无差异", str(inc_block["verification"]["diffs"]))
    cov = inc_block["coverage"]
    check(cov["mechanisms"] == anchors["adjustment_coverage"]["mechanisms"],
          "重算覆盖机关集合正确", str(cov["mechanisms"]))
    check(cov["clues"] == anchors["adjustment_coverage"]["clues"],
          "重算覆盖线索集合正确", str(cov["clues"]))
    reused_mechs = set(inc_block["reused"]["mechanisms"])
    check({"M06", "M07", "M08"} <= reused_mechs and not ({"M01", "M03", "M05"} & reused_mechs),
          "未受影响机关复用基线结果", str(sorted(reused_mechs)))
    check({"C_RUNE", "C_KEY", "C_CODE"} <= set(inc_block["reused"]["clues"]),
          "未受影响线索复用基线结果")
    check(inc_block["scoped_recompute"]["scoped_migration_count"] > 0, "局部引擎实际执行了覆盖集合内迁移")

    patched_rec_path = REC_DIR / "patched_full.json"
    pf = run_cli("full", "--sample", str(patched_dir.relative_to(ROOT)), "--out", str(patched_rec_path), "--quiet")
    check(pf.returncode == 0, "调整后工程可独立全量推演", pf.stderr)
    patched_rec = load_json(patched_rec_path)
    diffs = compare_records(inc_rec, patched_rec)
    check(not diffs, "增量记录与调整后从零全量记录逐项相同", "; ".join(diffs[:10]))

    exp = anchors["adjusted_expectations"]
    po = patched_rec["simulation"]["mech_outcomes"]
    check(po["M05"]["fire_step"] == exp["M05_fire_step"], "调整后 M05 于第5步触发（灯亮）", str(po["M05"]))
    check(po["M03"]["fire_step"] == exp["M03_fire_step"] and po["M04"]["fire_step"] == exp["M04_fire_step"],
          "调整后互斥对 M03/M04 均于第4步触发")
    check(patched_rec["clue_paths"]["C_LAMP_CLUE"]["unlock_step"] == exp["C_LAMP_CLUE_unlock_step"],
          "调整后 C_LAMP_CLUE 第5步可达")
    check(patched_rec["clue_paths"]["C_TWIN"]["unlock_step"] == exp["C_TWIN_unlock_step"],
          "调整后 C_TWIN 随壁画前置在第5步解锁")
    check(patched_rec["clue_paths"]["C_MASTER"]["reachable"]
          and patched_rec["clue_paths"]["C_MASTER"]["unlock_step"] == exp["C_MASTER_unlock_step"],
          "调整后 C_MASTER 全部前置满足并可达")
    check(patched_rec["diagnosis"]["C_MASTER"]["reachable"] is True, "调整后 C_MASTER 不再有阻断归因")

    # ---- 8. 记录确定性：重复运行字节一致 ----
    print("\n[8] 记录与样本重复运行确定性")
    det_a = REC_DIR / "det_full_a.json"
    det_b = REC_DIR / "det_full_b.json"
    run_cli("full", "--sample", "samples/generated", "--out", str(det_a), "--quiet")
    run_cli("full", "--sample", "samples/generated", "--out", str(det_b), "--quiet")
    check(det_a.read_bytes() == det_b.read_bytes(), "同一全量样本重复推演记录字节完全相同")

    det_inc_a = REC_DIR / "det_inc_a.json"
    det_inc_b = REC_DIR / "det_inc_b.json"
    ia = run_cli("incremental", "--sample", "samples/generated", "--base", str(base_path),
                 "--adjustments", "samples/generated/adjustments.json", "--out", str(det_inc_a))
    ib = run_cli("incremental", "--sample", "samples/generated", "--base", str(base_path),
                 "--adjustments", "samples/generated/adjustments.json", "--out", str(det_inc_b))
    check(ia.returncode == 0 and ib.returncode == 0, "两次增量推演均成功")
    check(det_inc_a.read_bytes() == det_inc_b.read_bytes(), "同一调整序列重复增量记录字节完全相同")

    # ---- 汇总 ----
    print("\n" + "=" * 72)
    if FAILURES:
        print(f"验收未通过：{len(FAILURES)} 项失败 / 共 {CHECKS} 项检查")
        for item in FAILURES:
            print(item)
        print("=" * 72)
        return 1
    print(f"ACCEPTANCE PASSED：全部 {CHECKS} 项检查通过")
    print(f"记录目录：{REC_DIR}")
    print("=" * 72)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
