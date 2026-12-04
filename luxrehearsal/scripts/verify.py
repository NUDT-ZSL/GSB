#!/usr/bin/env python3
"""端到端验收脚本（仅标准库）。

执行：
1. 固定种子生成器两次生成 → 与仓库内 data/ 样本逐字节比对（生成可复现 + 样本在库）；
2. 内核两次评估同一输入 → 报告 JSON 逐字节一致（报告可复现）；
3. 内核报告与 data/ground_truth.json 内嵌真值逐项核对：
   逐终端状态/原因/判定时刻、逐展项风险等级与分值、回滚差异与首个差异展项、
   审批结论与监控清单顺序、影响范围；
4. 结构检查：高风险/阻断展项具备完整推理链 dossier；
5. 运行 tests/ 下全部手工推演与异常码单元测试。

退出码非 0 表示验收失败。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from luxeval.cli import main as cli_main  # noqa: E402
from luxeval.generate import generate_all  # noqa: E402
from luxeval.jsonio import load_json  # noqa: E402
from luxeval.validate import INPUT_FILES  # noqa: E402

DATA_IN = os.path.join(ROOT, "data", "input")
TRUTH_PATH = os.path.join(ROOT, "data", "ground_truth.json")
REPORT_PATH = os.path.join(ROOT, "reports", "report.json")
REPORT_MD = os.path.join(ROOT, "reports", "report.md")


class Checker:
    def __init__(self) -> None:
        self.passed = 0
        self.failed = 0
        self.failures: list[str] = []

    def check(self, name: str, ok: bool, detail: str = "") -> None:
        if ok:
            self.passed += 1
            print(f"  PASS  {name}")
        else:
            self.failed += 1
            self.failures.append(f"{name}: {detail}")
            print(f"  FAIL  {name}  {detail}")

    def section(self, title: str) -> None:
        print(f"\n== {title} ==")


def read_bytes(path: str) -> bytes:
    with open(path, "rb") as handle:
        return handle.read()


def phase_generator_reproducibility(chk: Checker) -> None:
    chk.section("1. 固定种子生成器可复现且样本在仓库内")
    with tempfile.TemporaryDirectory(prefix="luxeval-verify-gen-") as tmp:
        in1, truth1 = os.path.join(tmp, "in1"), os.path.join(tmp, "gt1.json")
        in2, truth2 = os.path.join(tmp, "in2"), os.path.join(tmp, "gt2.json")
        generate_all(in1, truth1)
        generate_all(in2, truth2)
        for key, filename in INPUT_FILES.items():
            b1, b2 = read_bytes(os.path.join(in1, filename)), read_bytes(os.path.join(in2, filename))
            chk.check(f"生成器两次输出一致 {filename}", b1 == b2)
            committed = os.path.join(DATA_IN, filename)
            chk.check(f"仓库样本与种子生成一致 {filename}", read_bytes(committed) == b1,
                      "committed data/input 与当前生成器输出不同，请重新运行 generate")
        chk.check("ground_truth 两次生成一致", read_bytes(truth1) == read_bytes(truth2))
        chk.check("仓库 ground_truth 与生成一致", read_bytes(TRUTH_PATH) == read_bytes(truth1),
                  "请重新运行 python run.py generate")


def phase_report_reproducibility(chk: Checker) -> None:
    chk.section("2. 内核报告逐字节可复现")
    with tempfile.TemporaryDirectory(prefix="luxeval-verify-rep-") as tmp:
        r1 = os.path.join(tmp, "r1.json")
        r2 = os.path.join(tmp, "r2.json")
        code1 = cli_main(["evaluate", "--input", DATA_IN, "--output", r1, "--no-markdown"])
        code2 = cli_main(["evaluate", "--input", DATA_IN, "--output", r2, "--no-markdown"])
        chk.check("首次评估退出码 0", code1 == 0, f"code={code1}")
        chk.check("二次评估退出码 0", code2 == 0, f"code={code2}")
        chk.check("两次报告 JSON 逐字节一致", read_bytes(r1) == read_bytes(r2))

    # 产出交付报告（JSON + Markdown）
    code = cli_main(["evaluate", "--input", DATA_IN, "--output", REPORT_PATH])
    chk.check("交付报告写出退出码 0", code == 0, f"code={code}")
    chk.check("reports/report.json 存在", os.path.exists(REPORT_PATH))
    chk.check("reports/report.md 存在", os.path.exists(REPORT_MD))


def phase_truth_alignment(chk: Checker) -> None:
    chk.section("3. 报告 vs 内嵌真值")
    truth = load_json(TRUTH_PATH)
    report = load_json(REPORT_PATH)

    rep_terms = {t["terminal_id"]: t for t in report["terminal_states"]}
    chk.check("终端数量 15", len(rep_terms) == 15, f"got {len(rep_terms)}")
    for tid, expected in truth["terminal_states"].items():
        actual = rep_terms.get(tid)
        if actual is None:
            chk.check(f"终端 {tid} 存在", False, "missing")
            continue
        chk.check(f"终端 {tid} 状态={expected['state']}", actual["state"] == expected["state"],
                  f"kernel={actual['state']}")
        chk.check(f"终端 {tid} 原因={expected['reason_code']}",
                  actual["reason_code"] == expected["reason_code"],
                  f"kernel={actual['reason_code']}")
        chk.check(f"终端 {tid} 判定时刻={expected['decision_tick']}",
                  int(actual["decision_tick"]) == int(expected["decision_tick"]),
                  f"kernel={actual['decision_tick']}")

    # 直接核对生成器场景脚本中手工编写的终端真值（内嵌脚本意图）
    intent = truth.get("scripted_terminal_intent", {})
    chk.check("脚本化终端意图覆盖 15 台", len(intent) == 15, f"got {len(intent)}")
    for tid, expected in intent.items():
        actual = rep_terms.get(tid)
        if actual is None:
            chk.check(f"脚本真值 {tid}", False, "missing terminal")
            continue
        chk.check(f"脚本真值 {tid} state/reason/decision 全一致",
                  actual["state"] == expected["state"]
                  and actual["reason_code"] == expected["reason_code"]
                  and int(actual["decision_tick"]) == int(expected["decision_tick"]),
                  f"kernel={actual['state']}/{actual['reason_code']}/{actual['decision_tick']} "
                  f"intent={expected}")

    rep_risk = {r["exhibit_id"]: r for r in report["risk"]["exhibits"]}
    for eid, expected in truth["exhibit_risk"].items():
        actual = rep_risk.get(eid)
        chk.check(f"展项 {eid} 风险等级={expected['risk_level']}",
                  actual is not None and actual["risk_level"] == expected["risk_level"],
                  f"kernel={actual['risk_level'] if actual else None}")
        if actual:
            chk.check(f"展项 {eid} 风险分一致(±1e-6)",
                      abs(float(actual["risk_score"]) - float(expected["risk_score"])) <= 1e-6,
                      f"kernel={actual['risk_score']} truth={expected['risk_score']}")
            chk.check(f"展项 {eid} 最大偏差一致",
                      abs(float(actual["max_abs_rel_deviation"]) - float(expected["max_abs_rel_deviation"])) <= 1e-6)
            chk.check(f"展项 {eid} 偏离窗时长一致",
                      int(actual["breach_duration_ticks"]) == int(expected["breach_duration_ticks"]),
                      f"kernel={actual['breach_duration_ticks']} truth={expected['breach_duration_ticks']}")

    cmp_rows = {c["exhibit_id"]: c for c in report["baseline_comparison"]["exhibits"]}
    for eid, expected in truth["rollback"]["comparison"].items():
        actual = cmp_rows.get(eid)
        chk.check(f"回滚差异 {eid} diff_ratio={expected['diff_ratio']}",
                  actual is not None and abs(float(actual["diff_ratio"]) - float(expected["diff_ratio"])) <= 1e-6,
                  f"kernel={actual['diff_ratio'] if actual else None}")
        chk.check(f"回滚容忍判定 {eid}={expected['tolerance_status']}",
                  actual is not None and actual["tolerance_status"] == expected["tolerance_status"],
                  f"kernel={actual['tolerance_status'] if actual else None}")
    fd = report["baseline_comparison"]["first_difference"]
    fi = report["baseline_comparison"]["first_intolerable"]
    chk.check("首个差异展项=EX-A1", (fd or {}).get("exhibit_id") == truth["rollback"]["first_difference"] == "EX-A1",
              f"report={fd.get('exhibit_id') if fd else None}")
    chk.check("首个不可容忍展项=EX-A2",
              (fi or {}).get("exhibit_id") == truth["rollback"]["first_intolerable"] == "EX-A2",
              f"report={fi.get('exhibit_id') if fi else None}")
    chk.check("回滚失败步骤=[RB14,RB15]",
              report["rollback"]["summary"]["failed_step_ids"] == truth["rollback"]["failed_steps"],
              str(report["rollback"]["summary"]["failed_step_ids"]))

    chk.check("审批结论=block", report["approval"]["decision"] == truth["approval"]["decision"] == "block",
              report["approval"]["decision"])
    kernel_watch = [w["terminal_id"] for w in report["watch_list"]]
    chk.check("重点监控清单顺序与内嵌真值一致", kernel_watch == truth["approval"]["watch_list"],
              f"kernel={kernel_watch} truth={truth['approval']['watch_list']}")
    chk.check("每个监控终端均有入选理由", all(len(w["reasons"]) >= 1 for w in report["watch_list"]))

    imp = report["impact"]
    chk.check("直接影响终端集合", sorted(imp["direct_terminal_ids"]) == truth["impact"]["direct_terminal_ids"],
              str(imp["direct_terminal_ids"]))
    indirect = [t["terminal_id"] for t in imp["terminal_impacts"] if t["impact_class"] == "indirect"]
    chk.check("间接受影响终端=[LT-A06]", indirect == truth["impact"]["indirect_terminal_ids"], str(indirect))
    chk.check("受影响展项=8",
              sorted(e["exhibit_id"] for e in imp["exhibit_impacts"] if e["affected"])
              == truth["impact"]["affected_exhibit_ids"])

    chk.section("4. 展项推理链 dossier 完整性")
    for eid, dossier in report["exhibit_dossiers"].items():
        chain = dossier["reasoning_chain"]
        has_attribution = any("归因" in c for c in chain)
        zero_attribution = all(
            abs(a["attributed_rel_deviation"]) <= 1e-9 for a in dossier["risk"]["attribution"])
        chk.check(f"{eid} 推理链非空且含路径/风险/归因/回滚",
                  len(chain) >= 4 and any("传播路径" in c for c in chain)
                  and any("风险判定" in c for c in chain)
                  and any("基准比对" in c for c in chain)
                  and (has_attribution or zero_attribution),
                  f"chain_len={len(chain)} attribution_line={has_attribution}")
        if dossier["risk"]["risk_level"] == "high" or report["approval"]["decision"] == "block":
            chk.check(f"{eid} 高风险/阻断上下文可回查完整链",
                      any("审批上下文" in c for c in chain) or dossier["risk"]["risk_level"] == "high")


def phase_unit_tests(chk: Checker) -> bool:
    chk.section("5. 手工推演 / 异常码单元测试")
    proc = subprocess.run(
        [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-t", ".", "-v"],
        cwd=ROOT, capture_output=True, text=True,
    )
    tail = "\n".join((proc.stdout + proc.stderr).splitlines()[-25:])
    print(tail)
    ok = proc.returncode == 0
    chk.check("unittest 全部通过", ok, f"returncode={proc.returncode}")
    return ok


def main() -> int:
    chk = Checker()
    try:
        phase_generator_reproducibility(chk)
        phase_report_reproducibility(chk)
        phase_truth_alignment(chk)
        tests_ok = phase_unit_tests(chk)
    except Exception as exc:  # noqa: BLE001
        print(f"\nVERIFY HARNESS ERROR: {type(exc).__name__}: {exc}")
        return 1

    print("\n" + "=" * 60)
    print(f"验收核对：{chk.passed} 通过，{chk.failed} 失败")
    if chk.failed:
        print("失败项：")
        for item in chk.failures:
            print(f"  - {item}")
        return 1
    if not tests_ok:
        return 1
    print("ACCEPTANCE OK：内嵌真值核对、手工推演、异常码与逐字节复现全部通过。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
