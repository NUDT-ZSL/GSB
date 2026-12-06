#!/usr/bin/env python3
"""验收核对器：汇总生成器真值、越限叠加保护、修订局部/全量一致、重启续算一致等证据。

由 ``run_acceptance.sh`` 在全部 CLI 流程与单元测试之后调用；也可单独运行：
    python3 scripts/acceptance_checks.py
结论写入 ``evidence/ACCEPTANCE_REPORT.md``，全部通过时退出码 0。
"""

from __future__ import annotations

import ast
import json
import os
import shutil
import sys
import tempfile
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from prosthetic_train.config import load_config_dir  # noqa: E402
from prosthetic_train.deps import compare_accounts  # noqa: E402
from prosthetic_train.generator import DEFAULT_SEED, generate_sample  # noqa: E402
from prosthetic_train.store import read_record  # noqa: E402
from prosthetic_train.truth_ref import compare_record_to_truth  # noqa: E402

EVIDENCE = os.path.join(ROOT, "evidence")


class Report:
    def __init__(self):
        self.checks: list[dict[str, str]] = []

    def add(self, cid: str, name: str, passed: bool, detail: str) -> None:
        self.checks.append({"id": cid, "name": name,
                            "passed": "PASS" if passed else "FAIL", "detail": detail})
        print(f"[{ 'PASS' if passed else 'FAIL' }] {cid}: {name} — {detail}")

    @property
    def all_passed(self) -> bool:
        return all(c["passed"] == "PASS" for c in self.checks)

    def write_markdown(self) -> str:
        lines = [
            "# 假肢训练推演系统 — 验收报告",
            "",
            f"- 生成时间(UTC): {datetime.now(timezone.utc).isoformat(timespec='seconds')}",
            f"- Python: {sys.version.split()[0]}",
            f"- 结论: **{'全部通过 ✅' if self.all_passed else '存在失败 ❌'}**",
            "",
            "| 编号 | 验收项 | 结果 | 证据/说明 |",
            "| --- | --- | --- | --- |",
        ]
        for c in self.checks:
            detail = c["detail"].replace("|", "\\|")
            lines.append(f"| {c['id']} | {c['name']} | {c['passed']} | {detail} |")
        lines += [
            "",
            "## 验收口径",
            "",
            "1. 生成器真值（独立参考实现 `truth_ref.py`）与引擎账目逐时刻、逐关节整数相等。",
            "2. 越限叠加样本在 t=4..7 膝、t=14..15 踝、t=19 髋触发对应层级保护，归因可复核。",
            "3. 修订膝关节力矩上限后，依赖闭包局部重算与全量重算 60 个关节单元逐格一致。",
            "4. t=9 模拟崩溃后检查点续算账目与一次性全量重放完全一致。",
            "5. 固定种子重复生成产物逐字节相同；非法参数夹具检出全部缺陷类型。",
        ]
        path = os.path.join(EVIDENCE, "ACCEPTANCE_REPORT.md")
        os.makedirs(EVIDENCE, exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("\n".join(lines) + "\n")
        return path


def check_stdlib_only(rep: Report) -> None:
    allowed = set(getattr(sys, "stdlib_module_names", set()))
    offenders = []
    pkg_dir = os.path.join(ROOT, "prosthetic_train")
    for filename in sorted(os.listdir(pkg_dir)):
        if not filename.endswith(".py"):
            continue
        tree = ast.parse(open(os.path.join(pkg_dir, filename), encoding="utf-8").read())
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".")[0]
                    if top not in allowed and top != "prosthetic_train":
                        offenders.append(f"{filename}: import {alias.name}")
            elif isinstance(node, ast.ImportFrom) and node.module:
                top = node.module.split(".")[0]
                if node.level == 0 and top not in allowed and top != "prosthetic_train":
                    offenders.append(f"{filename}: from {node.module} import ...")
    rep.add("C01", "仅使用 Python 标准库", not offenders,
            "包内第三方导入: 无" if not offenders else "; ".join(offenders))


def check_unit_log(rep: Report) -> None:
    log_path = os.path.join(EVIDENCE, "unittest.log")
    if not os.path.isfile(log_path):
        rep.add("C02", "单元测试 20 项", False, "缺少 evidence/unittest.log（请先运行 run_acceptance.sh）")
        return
    text = open(log_path, encoding="utf-8", errors="replace").read()
    ok = ("OK" in text) and ("FAILED" not in text)
    count = ""
    for line in text.splitlines():
        if line.startswith("Ran "):
            count = line.strip()
    rep.add("C02", "单元测试全部通过", ok, count or "见 evidence/unittest.log")


def check_canonical_record(rep: Report) -> None:
    path = os.path.join(ROOT, "records", "canonical", "record.json")
    if not os.path.isfile(path):
        rep.add("C03", "内置 params 全量推演记录", False, f"缺少 {path}")
        return
    record = read_record(path)
    ticks = {t["t"]: t for t in record["ticks"]}
    checks = []
    checks.append(len(record["events"]) == 7)
    checks.append(ticks[6]["joints"]["knee"]["demand_fp"] == 63140)
    checks.append(ticks[6]["joints"]["knee"]["applied_fp"] == 60000)
    checks.append(ticks[15]["joints"]["ankle"]["angle_fp"] == 45000)
    checks.append(ticks[19]["joints"]["hip"]["applied_fp"] == 0)
    posture = next(i for i in ticks[19]["execution_sequence"] if i["action_id"] == "a_hip_posture")
    checks.append(posture["provenance"] == "deferred" and posture["deferred_from"] == 17)
    passed = all(checks)
    rep.add("C03", "canonical 逐时刻账目与手工真值锚点", passed,
            f"事件 {record['event_count']} 条；t6膝 demand=63140/applied=60000；"
            f"t15踝角度钳位45000；t19髋急停applied=0；姿态动作顺延2次后执行")


def check_sample_truth(rep: Report) -> None:
    truth_path = os.path.join(ROOT, "samples", f"seed_{DEFAULT_SEED}", "truth.json")
    record_path = os.path.join(ROOT, "records", "sample", "record.json")
    if not (os.path.isfile(truth_path) and os.path.isfile(record_path)):
        rep.add("C04", "生成器真值核对", False, "缺少样本 truth 或样本记录")
        return
    truth = json.load(open(truth_path, encoding="utf-8"))
    record = read_record(record_path)
    result = compare_record_to_truth(record, truth)
    rep.add("C04", f"种子 {DEFAULT_SEED} 生成样本真值逐格一致", result["consistent"],
            f"比对 {result['compared_ticks']} 时刻 / {result['compared_joint_cells']} 关节单元，"
            f"分歧 {result['mismatch_count']} 处")


def check_overlay_protection(rep: Report) -> None:
    record = read_record(os.path.join(ROOT, "records", "sample", "record.json"))
    events = {(e["t"], e["joint"]): e for e in record["events"]}
    expected = [
        ((4, "knee"), "multi_action_overlay", "LOCK_JOINT"),
        ((14, "ankle"), "fatigue_assisted", "CLAMP_JOINT"),
        ((19, "hip"), "action_setting_over_limit", "EMERGENCY_STOP"),
    ]
    details = []
    ok = True
    for key, verdict, code in expected:
        event = events.get(key)
        good = event is not None and event["attribution"]["verdict"] == verdict \
            and event["protection_code"] == code
        ok &= good
        details.append(f"{key}->{verdict}/{code}:{'OK' if good else 'MISSING'}")
    rep.add("C05", "越限叠加样本保护裁决与归因", ok, "; ".join(details))


def check_revision(rep: Report) -> None:
    comp_path = os.path.join(ROOT, "records", "revise_sample", "comparison.json")
    report_path = os.path.join(ROOT, "records", "revise_sample", "revision_report.json")
    if not (os.path.isfile(comp_path) and os.path.isfile(report_path)):
        rep.add("C06", "修订后局部 vs 全量重算", False, "缺少 revise_sample 产物")
        return
    comp = json.load(open(comp_path, encoding="utf-8"))
    rev = json.load(open(report_path, encoding="utf-8"))
    closure_actions = set(rev["closure"]["affected_actions"])
    expected_actions = {"a_squat_down", "a_squat_up", "a_step_knee"}
    ok = (comp["consistent"] and comp["diff_count"] == 0
          and comp["events_consistent"] and closure_actions == expected_actions
          and rev["local_vs_full"]["consistent"])
    rep.add("C06", "膝上限 60.463→48.000 局部闭包重算与全量一致", ok,
            f"闭包动作={sorted(closure_actions)}；重算时刻={rev['closure']['recompute_ticks'][0]}.."
            f"{rev['closure']['recompute_ticks'][-1]}（共{len(rev['closure']['recompute_ticks'])}）；"
            f"比对分歧={comp['diff_count']}，事件一致={comp['events_consistent']}；"
            f"基线变化字段={rev['revision_impact_vs_baseline']['diff_count']}")


def check_resume(rep: Report) -> None:
    resume_path = os.path.join(ROOT, "records", "resume", "record.json")
    canonical_path = os.path.join(ROOT, "records", "canonical", "record.json")
    if not (os.path.isfile(resume_path) and os.path.isfile(canonical_path)):
        rep.add("C07", "崩溃续算与全量重放一致", False, "缺少 resume/canonical 记录")
        return
    resume = read_record(resume_path)
    canonical = read_record(canonical_path)
    result = compare_accounts(resume, canonical)
    ckpt = os.path.join(ROOT, "records", "resume", "record.json.checkpoint.json")
    ckpt_info = ""
    if os.path.isfile(ckpt):
        checkpoint = json.load(open(ckpt, encoding="utf-8"))
        ckpt_info = f"检查点 last_complete_tick={checkpoint['last_complete_tick']}；"
    rep.add("C07", "t=9 崩溃后续算账目逐时刻一致", result["consistent"],
            ckpt_info + f"关节单元 {result['joint_cells_compared']}，分歧 {result['diff_count']}")


def check_ankle_revision(rep: Report) -> None:
    comp_path = os.path.join(ROOT, "records", "revise_ankle", "comparison.json")
    report_path = os.path.join(ROOT, "records", "revise_ankle", "revision_report.json")
    if not (os.path.isfile(comp_path) and os.path.isfile(report_path)):
        rep.add("C10", "踝上限修订闭包局部/全量一致", False, "缺少 records/revise_ankle 产物")
        return
    comp = json.load(open(comp_path, encoding="utf-8"))
    rev = json.load(open(report_path, encoding="utf-8"))
    closure_actions = set(rev["closure"]["affected_actions"])
    expected_actions = {"a_ankle_march", "a_ankle_push"}
    impact = rev["revision_impact_vs_baseline"]
    ok = (comp["consistent"] and comp["diff_count"] == 0
          and closure_actions == expected_actions
          and rev["closure"]["first_closure_tick"] == 9
          and impact["diff_count"] >= 2)
    rep.add("C10", "踝上限 30.687→22.000 闭包重算与全量一致", ok,
            f"闭包动作={sorted(closure_actions)}；首个受影响时刻 t=9；"
            f"局部/全量分歧={comp['diff_count']}；基线输出变化字段={impact['diff_count']}"
            f"（首个变化 {impact['first_divergence']['t'] if impact['first_divergence'] else '-'},"
            f"{impact['first_divergence']['joint'] if impact['first_divergence'] else '-'}）")


def check_invalid_fixture(rep: Report) -> None:
    config = load_config_dir(os.path.join(ROOT, "tests", "fixtures", "invalid_config"))
    codes = {e["code"] for e in config.report.errors}
    expected = {
        "joint_id_duplicate", "joint_parent_missing", "joint_hierarchy_cycle",
        "value_not_positive", "action_joint_missing", "priority_duplicate",
        "action_out_of_horizon", "field_not_integer", "mutex_action_missing",
    }
    missing = expected - codes
    rep.add("C08", "非法参数清单覆盖五类缺陷", not missing and len(config.report.errors) >= 10,
            f"检出错误 {len(config.report.errors)} 条、警告 {len(config.report.warnings)} 条；"
            f"缺失类型={sorted(missing) if missing else '无'}")


def check_generator_repeat(rep: Report) -> None:
    tmp = tempfile.mkdtemp(prefix="accept_gen_")
    try:
        d1 = os.path.join(tmp, "run1")
        d2 = os.path.join(tmp, "run2")
        m1 = generate_sample(DEFAULT_SEED, d1)
        m2 = generate_sample(DEFAULT_SEED, d2)
        same = True
        detail = []
        for name in m1["files"]:
            p1, p2 = os.path.join(d1, name), os.path.join(d2, name)
            b1 = open(p1, "rb").read()
            b2 = open(p2, "rb").read()
            if b1 != b2:
                same = False
                detail.append(f"{name} 不一致")
        same &= m1["files"] == m2["files"] and m1["contract_passed"]
        rep.add("C09", "固定整数种子重复生成完全相同", same,
                f"seed={DEFAULT_SEED}；4 个产物逐字节比对；契约全过={m1['contract_passed']}；"
                + ("; ".join(detail) if detail else "哈希一致"))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    os.makedirs(EVIDENCE, exist_ok=True)
    rep = Report()
    check_stdlib_only(rep)
    check_unit_log(rep)
    check_canonical_record(rep)
    check_sample_truth(rep)
    check_overlay_protection(rep)
    check_revision(rep)
    check_ankle_revision(rep)
    check_resume(rep)
    check_invalid_fixture(rep)
    check_generator_repeat(rep)
    report_path = rep.write_markdown()
    print("\n" + "=" * 78)
    print(f"验收核对结论: {'全部通过' if rep.all_passed else '存在失败'}（{len(rep.checks)} 项）")
    print(f"报告: {report_path}")
    return 0 if rep.all_passed else 1


if __name__ == "__main__":
    sys.exit(main())
