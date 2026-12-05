"""验收套件（对应任务“验收”条款）。

内容：
  1. 固定种子确定性：重复生成与工作区样本字节一致；
  2. 五个场景端到端运行，待测引擎与独立参考状态机逐事件核对一致；
  3. 人工样本硬断言：租约临界边界、多节点三级优先级决胜、
     恢复重加入再当选与重复段区间、主样本丢失窗口区间、无协调者分支；
  4. 非法输入结构化错误清单与 CLI 终止码；
  5. 连续性分析器在合成台账上对丢失/重复的精确判定。
"""
from __future__ import annotations

import filecmp
import copy
import os
import shutil
import subprocess
import sys
import tempfile
from typing import Any, Dict, List, Tuple

from .continuity import analyze_continuity
from .compare import compare_views, sut_canonical
from .generator import DEFAULT_SEED, PRESET_BUILDERS, generate_all
from .pipeline import run_scenario
from .validate import load_scenario_inputs, validate_model


class Report:
    def __init__(self) -> None:
        self.lines: List[str] = []
        self.failures: List[str] = []
        self.passes = 0

    def section(self, title: str) -> None:
        self.lines.append("")
        self.lines.append("==== %s ====" % title)

    def check(self, condition: bool, message: str) -> None:
        if condition:
            self.passes += 1
            self.lines.append("[PASS] %s" % message)
        else:
            self.failures.append(message)
            self.lines.append("[FAIL] %s" % message)

    def require(self, obj: Any, message: str) -> Any:
        self.check(obj is not None, message)
        return obj


def _election_at(result: Dict[str, Any], time_value: int) -> Dict[str, Any]:
    for election in result["elections"]:
        if election["time"] == time_value:
            return election
    return {}


def _dup(cont: Dict[str, Any], shard: str, lo: int, hi: int) -> Dict[str, Any]:
    for item in cont["duplicate_segments"]:
        if item["shard"] == shard and item["index_start"] == lo and item["index_end"] == hi:
            return item
    return {}


def _loss(cont: Dict[str, Any], shard: str, lo: int, hi: int) -> Dict[str, Any]:
    for item in cont["loss_windows"]:
        if item["shard"] == shard and item["index_start"] == lo and item["index_end"] == hi:
            return item
    return {}


def _check_determinism(root: str, report: Report) -> None:
    report.section("1. 固定种子确定性复现")
    tmp_a = tempfile.mkdtemp(prefix="cs_gen_a_")
    tmp_b = tempfile.mkdtemp(prefix="cs_gen_b_")
    try:
        names = list(PRESET_BUILDERS.keys())
        generate_all(tmp_a, seed=DEFAULT_SEED, names=names)
        generate_all(tmp_b, seed=DEFAULT_SEED, names=names)
        all_bytes_same = True
        for name in names:
            for filename in ("nodes.json", "lease_config.json", "events.json", "manifest.json"):
                path_a = os.path.join(tmp_a, name, filename)
                path_b = os.path.join(tmp_b, name, filename)
                if not filecmp.cmp(path_a, path_b, shallow=False):
                    all_bytes_same = False
                    report.check(False, "两次生成 %s/%s 不一致" % (name, filename))
                workspace_path = os.path.join(root, "inputs", name, filename)
                if os.path.exists(workspace_path) and not filecmp.cmp(
                        path_a, workspace_path, shallow=False):
                    all_bytes_same = False
                    report.check(False, "工作区样本 %s/%s 与同种子重新生成结果不一致"
                                 % (name, filename))
        report.check(all_bytes_same,
                     "同种子两次生成及工作区样本全部字节一致（%d 个场景）" % len(names))
    finally:
        shutil.rmtree(tmp_a, ignore_errors=True)
        shutil.rmtree(tmp_b, ignore_errors=True)


def _check_scenario_crosscheck(root: str, report: Report,
                                outcomes: Dict[str, Dict[str, Any]]) -> None:
    report.section("2. 五场景端到端 + 独立参考机逐事件核对")
    for name in PRESET_BUILDERS:
        outcome = run_scenario(os.path.join(root, "inputs", name),
                                records_root=os.path.join(root, "records"))
        outcomes[name] = outcome
        if not outcome["ok"]:
            report.check(False, "%s 输入校验意外失败：%s"
                         % (name, [e["conflict_type"] for e in outcome["errors"]]))
            continue
        comparison = outcome["comparison"]
        report.check(comparison["status"] == "match",
                     "%s 待测实现与参考状态机完全一致（选举/迁移/连续性）" % name)
        if comparison["first_divergence"]:
            diff = comparison["first_divergence"]
            report.lines.append("       首个分歧：seq=%s %s.%s sut=%r ref=%r"
                                % (diff["event_seq"], diff["component"], diff["field"],
                                   diff["sut_value"], diff["reference_value"]))


def _check_lease_critical(outcomes: Dict[str, Dict[str, Any]], report: Report) -> None:
    report.section("3. 人工样本：租约临界超时 + 优先级（lease_critical）")
    outcome = outcomes.get("lease_critical")
    if not outcome or not outcome["ok"]:
        report.check(False, "lease_critical 未成功运行")
        return
    result = outcome["result"]
    report.check(len(result["elections"]) == 1, "选举次数=1（实际 %d）"
                 % len(result["elections"]))
    election = _election_at(result, 17)
    report.check(bool(election), "选举触发时刻=逻辑 17（租约到期边界）")
    report.check(election.get("trigger", {}).get("kind") == "lease_expiry",
                 "触发类型=lease_expiry（实际 %s）"
                 % election.get("trigger", {}).get("kind"))
    report.check(election.get("seq") is not None, "选举记录携带事件序号 seq=%s"
                 % election.get("seq"))
    report.check(election.get("elected") == "N2", "当选节点=N2（实际 %s）"
                 % election.get("elected"))
    report.check(election.get("decision_basis") == "priority",
                 "决胜依据=priority（N2 优先级 80 > N3 70），实际 %s"
                 % election.get("decision_basis"))
    report.check(election.get("candidate_set") == ["N2", "N3"],
                 "竞选集合=[N2,N3]（原协调者 N1 排除），实际 %s"
                 % election.get("candidate_set"))
    n1_near_boundary = [r for r in result["lease_trajectory"]
                        if r["node"] == "N1" and r["time"] == 7
                        and r["from_phase"] == "valid" and r["to_phase"] == "near"
                        and r["remaining"] == 3]
    report.check(bool(n1_near_boundary),
                 "t=7 旧租约剩余=3 恰等于宽限期，valid→near 临界迁移存在")
    n1_renew_back = [r for r in result["lease_trajectory"]
                     if r["node"] == "N1" and r["time"] == 7
                     and r["to_phase"] == "valid" and r["reason"] == "lease_renew_ok"]
    report.check(bool(n1_renew_back), "t=7 临界续期成功后 near→valid")
    n1_expired = [r for r in result["lease_trajectory"]
                  if r["node"] == "N1" and r["to_phase"] == "expired" and r["time"] == 17]
    report.check(bool(n1_expired), "N1 在 t=17 租约过期并触发选举")
    orders = [row["shard"] for row in result["migrations"]]
    report.check(orders == ["S1_RAW", "S2_FLUX"],
                 "迁移顺序满足依赖先行：%s" % orders)
    report.check(all(row["old_node"] == "N1" and row["new_node"] == "N2"
                     and row["dependency_gate_satisfied"]
                     for row in result["migrations"]),
                 "两行迁移均为 N1→N2 且依赖门禁满足，含迁移前后位点")
    totals = result["continuity"]["totals"]
    report.check(totals["loss_windows"] == 0 and totals["duplicate_segments"] == 0,
                 "健康临界样本无丢失/重复（loss=%d dup=%d）"
                 % (totals["loss_windows"], totals["duplicate_segments"]))


def _check_multi_election(outcomes: Dict[str, Dict[str, Any]], report: Report) -> None:
    report.section("4. 人工样本：多节点同时竞选与三级优先级（multi_election）")
    outcome = outcomes.get("multi_election")
    if not outcome or not outcome["ok"]:
        report.check(False, "multi_election 未成功运行")
        return
    result = outcome["result"]
    election = _election_at(result, 18)
    report.check(len(result["elections"]) == 1 and bool(election), "t=18 单次选举")
    report.check(election.get("candidate_set") == ["N2", "N3", "N4"],
                 "三个节点同时进入竞选集合：%s" % election.get("candidate_set"))
    criteria = [r["criterion"] for r in election.get("rounds", [])]
    report.check(criteria == ["priority", "effective_health", "servable_shards"],
                 "逐级比较顺序=优先级→健康等级→可服务分片数：%s" % criteria)
    rounds = election.get("rounds", [])
    report.check(rounds[0]["survivors_after"] == ["N2", "N3", "N4"],
                  "优先级 90 三人全平，全部存活")
    report.check(rounds[1]["survivors_after"] == ["N3", "N4"],
                  "健康等级 90 平票：N2(70) 被淘汰，N3/N4 存活")
    report.check(rounds[2]["survivors_after"] == ["N4"],
                  "可服务分片数 N4=5 > N3=3 > N2=2，N4 胜出")
    report.check(election.get("elected") == "N4", "当选=N4（实际 %s）"
                 % election.get("elected"))
    report.check(election.get("decision_basis") == "servable_shards_tiebreak",
                 "决胜依据记录为 servable_shards_tiebreak（实际 %s）"
                 % election.get("decision_basis"))
    orders = [row["shard"] for row in result["migrations"]]
    report.check(orders == ["S1_RAW", "S2_TURB", "S3_CO2", "S4_CH4"],
                 "DAG 迁移顺序（含分支汇聚 S4）：%s" % orders)
    report.check(all(row["new_node"] == "N4" for row in result["migrations"]),
                 "四个分片全部迁移到 N4")


def _check_rejoin(outcomes: Dict[str, Dict[str, Any]], report: Report) -> None:
    report.section("5. 故障恢复重新加入 + 重复段定位（rejoin）")
    outcome = outcomes.get("rejoin")
    if not outcome or not outcome["ok"]:
        report.check(False, "rejoin 未成功运行")
        return
    result = outcome["result"]
    elections = result["elections"]
    report.check(len(elections) == 2, "共 2 次选举（实际 %d）" % len(elections))
    first = _election_at(result, 18)
    second = _election_at(result, 48)
    report.check(first.get("trigger", {}).get("kind") == "heartbeat_loss"
                 and first.get("elected") == "N2",
                 "E1@18 心跳阈值触发，N2 接管（实际 %s/%s）"
                 % (first.get("trigger", {}).get("kind"), first.get("elected")))
    report.check(second.get("trigger", {}).get("kind") == "lease_expiry"
                 and second.get("elected") == "N1",
                 "E2@48 租约到期触发，恢复重加入的 N1 凭最高优先级再次当选（实际 %s/%s）"
                 % (second.get("trigger", {}).get("kind"), second.get("elected")))
    n1_roles = [(r["time"], r["to_role"], r["reason"])
                for r in result["role_trajectory"] if r["node"] == "N1"]
    role_path = [to_role for _t, to_role, _reason in n1_roles]
    report.check("offline" in role_path and "candidate" in role_path
                 and role_path[-1] == "coordinator",
                 "N1 角色轨迹经过 offline→standby(重加入)→candidate→coordinator：%s"
                 % role_path)
    rejoin_records = [r for r in result["role_trajectory"]
                      if r["node"] == "N1" and "rejoin" in r["reason"]]
    report.check(bool(rejoin_records), "存在 N1 恢复后重新加入记录：%s"
                 % [r["reason"] for r in rejoin_records])
    e2_rows = [row for row in result["migrations"] if row["election_id"] == "E2"]
    report.check([row["shard"] for row in e2_rows] == ["S1_RAW", "S2_FLUX", "S3_CO2"]
                 and all(row["old_node"] == "N2" and row["new_node"] == "N1"
                         for row in e2_rows),
                 "E2 迁移表为 N2→N1 且依赖顺序正确")
    cont = result["continuity"]
    dup_s1 = _dup(cont, "S1_RAW", 3, 5)
    dup_s2 = _dup(cont, "S2_FLUX", 18, 20)
    report.check(bool(dup_s1) and dup_s1.get("replay_node") == "N2"
                 and dup_s1.get("original_node") == "N1",
                 "定位 E1 回退重复段 S1_RAW 序号 3..5（数据时间 6..10）N1→N2 重放：%s"
                 % (dup_s1 or "未找到"))
    report.check(bool(dup_s2) and dup_s2.get("replay_node") == "N1"
                 and dup_s2.get("original_node") == "N2",
                 "定位 E2 回退重复段 S2_FLUX 序号 18..20（数据时间 36..40）N2→N1 重放：%s"
                 % (dup_s2 or "未找到"))
    report.check(cont["totals"]["duplicate_segments"] == 2,
                 "rejoin 样本重复段总数=2（实际 %d）"
                 % cont["totals"]["duplicate_segments"])


def _check_main(outcomes: Dict[str, Dict[str, Any]], report: Report) -> None:
    report.section("6. 固定种子主样本：主故障链与丢失窗口（main）")
    outcome = outcomes.get("main")
    if not outcome or not outcome["ok"]:
        report.check(False, "main 未成功运行")
        return
    result = outcome["result"]
    expected = [(48, "heartbeat_loss", "N2"), (72, "heartbeat_loss", "N3"),
                (135, "lease_expiry", "N1")]
    actual = [(e["time"], e["trigger"]["kind"], e["elected"])
              for e in result["elections"]]
    report.check(actual == expected,
                 "三次选举时刻/触发/当选完全符合脚本：%s" % actual)
    cont = result["continuity"]
    loss_e1_s1 = _loss(cont, "S1_RAW", 21, 24)
    loss_e2_s1 = _loss(cont, "S1_RAW", 33, 36)
    loss_e2_s2 = _loss(cont, "S2_TURB", 33, 36)
    report.check(bool(loss_e1_s1) and loss_e1_s1["start_time"] == 42
                 and loss_e1_s1["end_time"] == 48
                 and loss_e1_s1.get("related_election_id") == "E1",
                 "E1 丢失窗口 S1_RAW 序号21..24 / 时间42..48 关联 E1：%s"
                 % (loss_e1_s1 or "未找到"))
    report.check(bool(loss_e2_s1) and loss_e2_s1["start_time"] == 66
                 and loss_e2_s1["end_time"] == 72
                 and loss_e2_s1.get("related_election_id") == "E2",
                 "E2 丢失窗口 S1_RAW 序号33..36 / 时间66..72 关联 E2：%s"
                 % (loss_e2_s1 or "未找到"))
    report.check(bool(loss_e2_s2) and loss_e2_s2.get("related_election_id") == "E2",
                 "E2 丢失窗口 S2_TURB 序号33..36 关联 E2：%s"
                 % (loss_e2_s2 or "未找到"))
    report.check(cont["totals"]["loss_windows"] == 3
                 and cont["totals"]["loss_points"] == 12,
                 "主样本丢失窗口合计 3 段/12 点（实际 %d 段/%d 点）"
                 % (cont["totals"]["loss_windows"], cont["totals"]["loss_points"]))
    n1_final = result["final_state"]["coordinator"]
    report.check(n1_final == "N1", "故障恢复重加入后 N1 在 E3 重新成为协调者（最终 %s）"
                 % n1_final)
    report.check(len(result["migrations"]) == 12,
                 "三次选举共 12 行迁移（4 分片 × 3），实际 %d"
                 % len(result["migrations"]))


def _check_no_coordinator(outcomes: Dict[str, Dict[str, Any]], report: Report) -> None:
    report.section("7. 无协调者分支（no_coordinator）")
    outcome = outcomes.get("no_coordinator")
    if not outcome or not outcome["ok"]:
        report.check(False, "no_coordinator 未成功运行")
        return
    result = outcome["result"]
    report.check(len(result["elections"]) == 1, "触发 1 次选举")
    election = result["elections"][0]
    report.check(election["no_coordinator"] is True and election["elected"] is None,
                 "选举结果为无协调者、elected=None")
    reason = election.get("no_coordinator_reason", "")
    report.check("min_health=80" in reason and "N2" in reason and "N3" in reason,
                 "无协调者原因列出最低健康门槛与各节点排除依据：%s" % reason[:120])
    report.check(result["final_state"]["coordinator"] is None,
                 "最终协调者状态为 None")
    totals = result["continuity"]["totals"]
    report.check(totals["loss_windows"] >= 1,
                 "协调者空缺期间同步停止，产生丢失窗口 %d 段"
                 % totals["loss_windows"])


def _check_invalid_fixture(root: str, report: Report) -> None:
    report.section("8. 结构化校验错误清单与终止（tests/fixtures/invalid）")
    invalid_dir = os.path.join(root, "tests", "fixtures", "invalid")
    nodes_doc, config, events = load_scenario_inputs(invalid_dir)
    errors, model = validate_model(nodes_doc, config, events)
    conflict_types = {error["conflict_type"] for error in errors}
    required = {"duplicate_node_id", "grace_period_exceeds_lease_duration",
                "shard_owner_not_found", "dependency_cycle",
                "link_endpoint_not_found", "invalid_config_value"}
    report.check(required.issubset(conflict_types),
                 "汇总错误覆盖全部预期冲突类型：%s" % sorted(conflict_types))
    involved = {node_id for error in errors for node_id in error.get("ids", [])}
    report.check("N1" in involved and "S1" in involved and "S2" in involved
                 and "NX" in involved,
                 "每条错误携带涉及标识（N1/S1/S2/NX 等）")
    report.check(model is None and len(errors) >= 6,
                 "存在错误时模型返回 None 且错误数≥6（实际 %d）" % len(errors))
    proc = subprocess.run(
        [sys.executable, os.path.join(root, "run.py"), "validate",
         "--input", invalid_dir],
        cwd=root, capture_output=True, text=True, check=False)
    report.check(proc.returncode == 2,
                 "CLI validate 对非法样本以退出码 2 终止（实际 %s）" % proc.returncode)
    report.check("duplicate_node_id" in proc.stdout,
                 "CLI 标准输出包含结构化错误 JSON")


def _check_analyzer_synthetic(report: Report) -> None:
    report.section("9. 连续性分析器合成台账精确判定")
    arrivals = {
        "SX": [{"point_index": i, "time": 2 * i} for i in range(10)],
        "SY": [{"point_index": i, "time": 2 * i} for i in range(10)],
    }
    segments = [
        {"seg_id": "A1", "shard": "SX", "node": "A", "start_index": 0,
         "end_index": 5, "t_sync": 10},
        {"seg_id": "B1", "shard": "SX", "node": "B", "start_index": 3,
         "end_index": 9, "t_sync": 20},
        {"seg_id": "C1", "shard": "SY", "node": "A", "start_index": 0,
         "end_index": 2, "t_sync": 10},
        {"seg_id": "D1", "shard": "SY", "node": "C", "start_index": 8,
         "end_index": 9, "t_sync": 20},
    ]
    migrations = [
        {"election_id": "E1", "shard": "SX", "new_node": "B", "old_node": "A",
         "outcome": "rollback", "position_before": 5, "position_after": 3},
        {"election_id": "E2", "shard": "SY", "new_node": "C", "old_node": "A",
         "outcome": "skip_head", "position_before": 2, "position_after": 7},
    ]
    report_data = analyze_continuity(arrivals, segments, [], migrations, [],
                                    {"horizon": 18})
    loss_sy = _loss(report_data, "SY", 3, 7)
    dup_sx = _dup(report_data, "SX", 3, 5)
    report.check(bool(loss_sy) and loss_sy["start_time"] == 6
                 and loss_sy["end_time"] == 14 and loss_sy["related_election_id"] == "E2",
                 "合成丢失窗口 SY 序号3..7（时间6..14）精确识别：%s" % loss_sy)
    report.check(bool(dup_sx) and dup_sx["original_node"] == "A"
                 and dup_sx["replay_node"] == "B"
                 and dup_sx["data_start_time"] == 6 and dup_sx["data_end_time"] == 10,
                 "合成回退重复段 SX 序号3..5（时间6..10）A→B 精确识别：%s" % dup_sx)


def run_acceptance(root: str) -> Tuple[bool, List[str]]:
    report = Report()
    report.section("碳通量同步故障转移推演 · 验收套件")
    report.lines.append("工作区根目录：%s" % root)
    outcomes: Dict[str, Dict[str, Any]] = {}
    _check_determinism(root, report)
    _check_scenario_crosscheck(root, report, outcomes)
    _check_lease_critical(outcomes, report)
    _check_multi_election(outcomes, report)
    _check_rejoin(outcomes, report)
    _check_main(outcomes, report)
    _check_no_coordinator(outcomes, report)
    _check_invalid_fixture(root, report)
    _check_analyzer_synthetic(report)
    _check_comparator_detection(outcomes, report)

    report.section("验收汇总")
    report.lines.append("通过断言 %d 条；失败 %d 条。" % (report.passes, len(report.failures)))
    if report.failures:
        report.lines.append("失败项：")
        for failure in report.failures:
            report.lines.append("  - %s" % failure)
    else:
        report.lines.append("全部验收项通过：参考状态机逐事件一致，人工样本符合预期。")
    return not report.failures, report.lines


def _check_comparator_detection(outcomes: Dict[str, Dict[str, Any]],
                                report: Report) -> None:
    report.section("10. 比对器分歧检测能力（人为注入首个分歧）")
    outcome = outcomes.get("main")
    if not outcome or not outcome["ok"]:
        report.check(False, "main 结果缺失，无法测试比对器")
        return
    sut_view = sut_canonical(outcome["result"])
    ref_view = copy.deepcopy(outcome["reference"]["canonical"])
    first_election = ref_view["elections"][0]
    injected_seq = first_election["seq"]
    first_election["elected"] = "N99"
    comparison = compare_views(sut_view, ref_view)
    report.check(comparison["status"] == "mismatch",
                 "注入当选节点分歧后比对状态=mismatch")
    divergence = comparison.get("first_divergence")
    report.check(bool(divergence) and divergence["event_seq"] == injected_seq
                 and divergence["component"] == "election"
                 and divergence["field"].endswith(".elected")
                 and divergence["sut_value"] == "N2"
                 and divergence["reference_value"] == "N99",
                 "输出首个分歧事件序号=%s 及双方取值（sut=N2/ref=N99）：%s"
                 % (injected_seq, divergence))

    ref_view_2 = copy.deepcopy(outcome["reference"]["canonical"])
    ref_view_2["migrations"][0]["position_after"] = -999
    comparison_2 = compare_views(sut_view, ref_view_2)
    divergence_2 = comparison_2.get("first_divergence")
    report.check(comparison_2["status"] == "mismatch"
                 and divergence_2 is not None
                 and divergence_2["component"] == "migration"
                 and divergence_2["field"].endswith(".position_after"),
                 "迁移表位点分歧可定位到首个迁移行并给出双方取值：%s"
                 % (divergence_2 or "未检出"))
