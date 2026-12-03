"""独立校验入口：两次运行逐字段比对 + 人工构造工况复算 + 快照恢复一致性。"""

from __future__ import annotations

import json
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .config import config_from_dict
from .model import Observation, CODE_SEVERITY, result_of_code
from .windows import compute_instance_windows
from .grading import grade_window_result
from .dedup import resolve_duplicates
from .normalize import normalize_sample
from .gate import evaluate_gates, schedule_handover_requests
from .storage import Storage, SnapshotVersionError
from .pipeline import (
    run_pipeline, decision_fingerprint, diff_fingerprints,
    restore_latest, validate_snapshot_invariants,
)
from .timeutil import to_iso_cst
from .report import write_json

B = 1_796_256_000  # 2026-12-03T08:00:00+08:00，与内置样本同一时钟基准


@dataclass
class CheckResult:
    name: str
    passed: bool
    detail: str = ""


class CheckCollector:
    def __init__(self) -> None:
        self.results: list[CheckResult] = []

    def record(self, name: str, ok: bool, detail: str = "") -> CheckResult:
        self.results.append(CheckResult(name=name, passed=bool(ok), detail=detail))
        return self.results[-1]

    def check(self, name: str, condition: bool, detail: str = "") -> bool:
        self.record(name, condition, detail)
        return condition

    @property
    def all_passed(self) -> bool:
        return all(r.passed for r in self.results)


def _make_obs(*, row_no: int, instance_id: str, logical_time: int, code: int = 200,
              is_timeout: bool = False, firmware: str = "2.1.0",
              terminal_id: str = "T-CONST", latency_ms: float = 50.0) -> Observation:
    from .model import parse_firmware_version
    fw_tuple = parse_firmware_version(firmware)
    return Observation(
        uid=f"const-{instance_id}-{logical_time}-{row_no}",
        row_no=row_no, batch_id="BATCH-CONSTRUCTED",
        terminal_id=terminal_id, project_id="REBOUND", instance_id=instance_id,
        logical_time=logical_time, firmware=firmware, fw_tuple=fw_tuple,
        response_code=code, code_severity=CODE_SEVERITY[code],
        latency_ms=latency_ms, is_timeout=is_timeout or code == 504,
        result=result_of_code(code, is_timeout or code == 504),
        source_firmware_family="v2",
    )


def _base_config_dict(**overrides: Any) -> dict[str, Any]:
    cfg = {
        "window_size": 4,
        "gate": {"required_grade": "degraded", "wait_seconds": 60,
                 "eval_time": to_iso_cst(B + 170)},
        "thresholds": {
            "default_version": "t-v1",
            "default": {
                "consecutive_failures": {"degraded": 2, "unhealthy": 4},
                "timeout_ratio": {"degraded": 0.25, "unhealthy": 0.5},
            },
            "changes": [],
        },
    }
    if overrides:
        cfg.update(overrides)
    return cfg


# ---------------------------------------------------------------------------
# 构造工况 1：窗口统计 + 三档分级 + 跨指标取更严重
# ---------------------------------------------------------------------------
def check_window_and_grading(c: CheckCollector) -> None:
    cfg = config_from_dict(_base_config_dict(
        window_size=4,
        thresholds={
            "default_version": "t-v1",
            "default": {
                "consecutive_failures": {"degraded": 2, "unhealthy": 3},
                "timeout_ratio": {"degraded": 0.25, "unhealthy": 0.5},
            },
            "changes": [],
        },
    ))
    obs = [
        _make_obs(row_no=1, instance_id="T-WIN", logical_time=1, code=200),
        _make_obs(row_no=2, instance_id="T-WIN", logical_time=2, code=504, is_timeout=True, latency_ms=3000),
        _make_obs(row_no=3, instance_id="T-WIN", logical_time=3, code=500),
        _make_obs(row_no=4, instance_id="T-WIN", logical_time=4, code=500),
    ]
    windows = compute_instance_windows("T-WIN", obs, cfg)
    at_t3 = next(w for w in windows if w["eval_time"] == 3)
    at_t4 = next(w for w in windows if w["eval_time"] == 4)

    c.check("构造工况-窗口统计(t=4)：失败3/连续失败3/超时1/占比0.25/码分布",
            at_t4["window"] == {
                "obs_count": 4, "failure_count": 3, "consecutive_failures": 3,
                "timeout_count": 1, "timeout_ratio": 0.25,
                "code_distribution": {"200": 1, "500": 2, "504": 1},
            },
            detail=json.dumps(at_t4["window"], ensure_ascii=False))
    c.check("构造工况-窗口统计(t=3)：连续失败2/超时占比1/3",
            at_t3["window"]["consecutive_failures"] == 2
            and at_t3["window"]["timeout_count"] == 1
            and abs(at_t3["window"]["timeout_ratio"] - 0.333333) < 1e-6,
            detail=json.dumps(at_t3["window"], ensure_ascii=False))

    g_t4 = grade_window_result(at_t4, cfg)
    c.check("构造工况-分级(t=4)：连续失败触不健康(>=3)、超时占比触降级(>=0.25)，按更严重定 unhealthy",
            g_t4["grade"] == "unhealthy" and g_t4["decisive_metrics"] == ["consecutive_failures"],
            detail=f"grade={g_t4['grade']} basis={g_t4['trigger_basis']}")
    g_t3 = grade_window_result(at_t3, cfg)
    c.check("构造工况-分级(t=3)：两项均触降级边界，定 degraded",
            g_t3["grade"] == "degraded",
            detail=f"grade={g_t3['grade']} details={g_t3['metric_details']}")

    # 边界包含性：超时占比恰好等于不健康边界 0.5 时应判不健康
    obs_edge = [
        _make_obs(row_no=1, instance_id="T-EDGE", logical_time=1, code=504, is_timeout=True),
        _make_obs(row_no=2, instance_id="T-EDGE", logical_time=2, code=200),
    ]
    cfg_edge = config_from_dict(_base_config_dict(window_size=2))
    w_edge = compute_instance_windows("T-EDGE", obs_edge, cfg_edge)
    g_edge = grade_window_result(w_edge[-1], cfg_edge)
    c.check("构造工况-边界包含：超时占比=0.5 命中 unhealthy 边界(>=0.5)",
            g_edge["grade"] == "unhealthy", detail=g_edge["trigger_basis"][-1])


# ---------------------------------------------------------------------------
# 构造工况 2：阈值变更时刻跨窗口分段统计
# ---------------------------------------------------------------------------
def check_threshold_segmentation(c: CheckCollector) -> None:
    cfg_dict = _base_config_dict(window_size=5)
    cfg_dict["thresholds"]["changes"] = [{
        "version": "t-v2",
        "effective_time": B + 100,
        "thresholds": {
            "consecutive_failures": {"degraded": 3, "unhealthy": 5},
            "timeout_ratio": {"degraded": 0.2, "unhealthy": 0.4},
        },
    }]
    cfg = config_from_dict(cfg_dict)
    obs = [
        _make_obs(row_no=1, instance_id="T-SEG", logical_time=B + 90, code=200),
        _make_obs(row_no=2, instance_id="T-SEG", logical_time=B + 95, code=500),
        _make_obs(row_no=3, instance_id="T-SEG", logical_time=B + 100, code=500),
        _make_obs(row_no=4, instance_id="T-SEG", logical_time=B + 105, code=200),
        _make_obs(row_no=5, instance_id="T-SEG", logical_time=B + 110, code=504, is_timeout=True),
    ]
    windows = compute_instance_windows("T-SEG", obs, cfg)
    w110 = next(w for w in windows if w["eval_time"] == B + 110)
    b = w110["boundaries"]
    seg_versions = [s["threshold_version"] for s in b["segments"]]
    seg_pre, seg_post = b["segments"]
    c.check("构造工况-分段：窗口跨变更时刻 100，切出 t-v1/t-v2 两段且登记 crossed_changes",
            seg_versions == ["t-v1", "t-v2"]
            and [x["version"] for x in b["crossed_changes"]] == ["t-v2"],
            detail=json.dumps({"segments": seg_versions, "crossed": b["crossed_changes"]},
                              ensure_ascii=False))
    c.check("构造工况-分段统计：变更前段 [90,95] 2 条/失败1/连续失败1/码分布",
            seg_pre["stats"]["obs_count"] == 2
            and seg_pre["stats"]["failure_count"] == 1
            and seg_pre["stats"]["consecutive_failures"] == 1
            and seg_pre["stats"]["code_distribution"] == {"200": 1, "500": 1},
            detail=json.dumps(seg_pre["stats"], ensure_ascii=False))
    c.check("构造工况-分段统计：变更后段 [100,110] 3 条/失败2/连续失败1/超时占比1/3",
            seg_post["stats"]["obs_count"] == 3
            and seg_post["stats"]["failure_count"] == 2
            and seg_post["stats"]["consecutive_failures"] == 1
            and seg_post["stats"]["timeout_count"] == 1
            and abs(seg_post["stats"]["timeout_ratio"] - 0.333333) < 1e-6,
            detail=json.dumps(seg_post["stats"], ensure_ascii=False))
    g110 = grade_window_result(w110, cfg)
    c.check("构造工况-变更后定级：整体 cf=1 未触 v2 连续失败边界3，tr=0.2 命中 v2 降级边界",
            g110["grade"] == "degraded" and g110["threshold_version"] == "t-v2",
            detail=g110["trigger_basis"][-1])
    w100 = next(w for w in windows if w["eval_time"] == B + 100)
    g100 = grade_window_result(w100, cfg)
    c.check("构造工况-边界时刻参数切换：t=100 已按 t-v2(cf降级=3) 定级，cf=2 判健康",
            g100["grade"] == "healthy" and g100["threshold_version"] == "t-v2",
            detail=g100["trigger_basis"][-1])


# ---------------------------------------------------------------------------
# 构造工况 3：同刻重复/冲突裁决规则
# ---------------------------------------------------------------------------
def check_dedup_rules(c: CheckCollector) -> None:
    fw_group = [
        _make_obs(row_no=1, instance_id="D-FW", logical_time=1000, firmware="1.0.0", code=500),
        _make_obs(row_no=2, instance_id="D-FW", logical_time=1000, firmware="2.0.0", code=200),
        _make_obs(row_no=3, instance_id="D-FW", logical_time=1000, firmware="3.0.0", code=200),
    ]
    kept, dropped, groups = resolve_duplicates(fw_group)
    c.check("构造工况-冲突裁决(固件优先)：3.0.0 记录胜出，弃用行1/2",
            len(kept) == 1 and kept[0].row_no == 3
            and sorted(d["row_no"] for d in dropped) == [1, 2]
            and any("固件版本优先级裁决优先于响应码严重度" in d["reason"] for d in dropped),
            detail=json.dumps([(d["row_no"], d["reason"][:80]) for d in dropped],
                              ensure_ascii=False))

    sev_group = [
        _make_obs(row_no=10, instance_id="D-SEV", logical_time=1000, firmware="2.1.3", code=200),
        _make_obs(row_no=11, instance_id="D-SEV", logical_time=1000, firmware="2.1.3", code=503),
    ]
    kept2, dropped2, _ = resolve_duplicates(sev_group)
    c.check("构造工况-冲突裁决(同固件严重度)：503 记录胜出，200 被弃并说明严重度",
            kept2[0].row_no == 11 and dropped2[0]["row_no"] == 10
            and "响应码严重度保留更严重观测" in dropped2[0]["reason"],
            detail=dropped2[0]["reason"])

    dup_group = [
        _make_obs(row_no=20, instance_id="D-DUP", logical_time=1000, firmware="2.1.0", code=200,
                  terminal_id="T-DUP", latency_ms=42.0),
        _make_obs(row_no=21, instance_id="D-DUP", logical_time=1000, firmware="2.1.0", code=200,
                  terminal_id="T-DUP", latency_ms=42.0),
    ]
    kept3, dropped3, _ = resolve_duplicates(dup_group)
    c.check("构造工况-完全重复：保留最早行#20，弃用行#21 且理由为完全重复补传",
            kept3[0].row_no == 20 and dropped3[0]["row_no"] == 21
            and "完全重复补传" in dropped3[0]["reason"], detail=dropped3[0]["reason"])


# ---------------------------------------------------------------------------
# 构造工况 4：门禁放行/超时拦截/等待剩余 + 交接排队
# ---------------------------------------------------------------------------
def check_normalization_dialects(c: CheckCollector) -> None:
    """三种固件方言的字段改名、毫秒/微秒换算与必填校验。"""
    sample = {"batches": [{
        "batch_id": "B-DIALECT",
        "records": [
            {  # v1：秒级 probe_time + 毫秒 latency_ms + 数值超时标记 + 字符串响应码
                "terminal_sn": "T-D1", "item_code": "REBOUND", "service_id": "R-DIAL",
                "probe_time": B, "fw_version": "1.2.0", "resp_code": "200",
                "latency_ms": 12.5, "timeout": 0,
            },
            {  # v2：毫秒 logical_ts + 微秒 rtt_us + 布尔 timed_out + 504
                "terminal_id": "T-D2", "project_id": "RADIO", "instance_id": "R-DIAL",
                "logical_ts": B * 1000 + 500, "firmware": "2.1.0", "code": 504,
                "rtt_us": 25000, "timed_out": True,
            },
            {  # v3：ISO ts + 浮点 delay_ms + 状态词 + Y/N 超时标记
                "tid": "T-D3", "proj": "MOISTURE", "svc": "R-DIAL",
                "ts": to_iso_cst(B + 30), "fw_ver": "3.0.1", "status": "OK",
                "delay_ms": 7.25, "timeout_flag": "N",
            },
            {  # 缺固件 -> 错误清单，带行号 4 与可识别终端
                "terminal_sn": "T-D4", "item_code": "REBOUND", "service_id": "R-DIAL",
                "probe_time": B, "resp_code": 200, "latency_ms": 1.0, "timeout": 0,
            },
        ],
    }]}
    observations, errors = normalize_sample(sample)
    by_term = {o.terminal_id: o for o in observations}
    ok_dialects = (
        len(observations) == 3
        and by_term["T-D1"].source_firmware_family == "v1"
        and by_term["T-D1"].logical_time == B and by_term["T-D1"].response_code == 200
        and abs(by_term["T-D1"].latency_ms - 12.5) < 1e-9
        and by_term["T-D2"].source_firmware_family == "v2"
        and by_term["T-D2"].logical_time == B and by_term["T-D2"].response_code == 504
        and by_term["T-D2"].is_timeout is True and by_term["T-D2"].result == "timeout"
        and abs(by_term["T-D2"].latency_ms - 25.0) < 1e-9
        and by_term["T-D3"].source_firmware_family == "v3"
        and by_term["T-D3"].logical_time == B + 30 and by_term["T-D3"].response_code == 200
        and abs(by_term["T-D3"].latency_ms - 7.25) < 1e-9
    )
    c.check("构造工况-固件方言归一：v1秒/毫秒、v2毫秒/微秒、v3 ISO/毫秒全部正确解析",
            ok_dialects,
            detail=json.dumps([o.to_dict() for o in observations], ensure_ascii=False))
    c.check("构造工况-必填校验：缺固件记录进入错误清单且带行号4与终端 T-D4",
            len(errors) == 1 and errors[0].row_no == 4
            and errors[0].terminal_id == "T-D4"
            and any("固件版本为必填" in r for r in errors[0].reasons),
            detail=json.dumps([e.to_dict() for e in errors], ensure_ascii=False))


def _gate_sample() -> dict[str, Any]:
    return {
        "base_time": B,
        "instances": [
            {"instance_id": "G-R1", "kind": "receiver", "name": "构造R1", "start_time": B},
            {"instance_id": "G-R2", "kind": "receiver", "name": "构造R2", "start_time": B},
            {"instance_id": "G-R3", "kind": "receiver", "name": "构造R3", "start_time": B + 80},
            {"instance_id": "G-R4", "kind": "receiver", "name": "构造R4", "start_time": B},
            {"instance_id": "G-S1", "kind": "storage", "name": "构造存储1", "start_time": None},
            {"instance_id": "G-A1", "kind": "auth", "name": "构造鉴权1", "start_time": None},
            {"instance_id": "G-S2", "kind": "storage", "name": "构造存储2", "start_time": None},
            {"instance_id": "G-S3", "kind": "storage", "name": "构造存储3", "start_time": None},
            {"instance_id": "G-S4", "kind": "storage", "name": "构造存储4", "start_time": None},
        ],
        "dependencies": [
            {"receiver": "G-R1", "depends_on": ["G-S1", "G-A1"]},
            {"receiver": "G-R2", "depends_on": ["G-S2"]},
            {"receiver": "G-R3", "depends_on": ["G-S3"]},
            {"receiver": "G-R4", "depends_on": ["G-S4"]},
        ],
        "requests": [
            {"request_id": "Q-01", "submit_time": to_iso_cst(B + 30),
             "target_instance": "G-R1", "project_id": "REBOUND", "packages": 1},
            {"request_id": "Q-02", "submit_time": to_iso_cst(B + 60),
             "target_instance": "G-R1", "project_id": "REBOUND", "packages": 1},
            {"request_id": "Q-03", "submit_time": to_iso_cst(B + 40),
             "target_instance": "G-R4", "project_id": "RADIO", "packages": 1},
            {"request_id": "Q-04", "submit_time": to_iso_cst(B + 90),
             "target_instance": "G-R3", "project_id": "MOISTURE", "packages": 1},
        ],
    }


def check_gate_and_queue(c: CheckCollector) -> None:
    cfg = config_from_dict(_base_config_dict(window_size=3))
    cfg.gate.wait_seconds = 100
    cfg.gate.eval_time = B + 100
    series = {
        "G-S1": [
            {"eval_time": B, "grade": "unhealthy", "grade_rank": 0},
            {"eval_time": B + 50, "grade": "degraded", "grade_rank": 1},
            {"eval_time": B + 60, "grade": "healthy", "grade_rank": 2},
        ],
        "G-A1": [{"eval_time": B, "grade": "healthy", "grade_rank": 2}],
        "G-S2": [
            {"eval_time": B, "grade": "unhealthy", "grade_rank": 0},
            {"eval_time": B + 20, "grade": "degraded", "grade_rank": 1},
        ],
        "G-S3": [
            {"eval_time": B, "grade": "unhealthy", "grade_rank": 0},
            {"eval_time": B + 100, "grade": "unhealthy", "grade_rank": 0},
        ],
        "G-S4": [
            {"eval_time": B, "grade": "unhealthy", "grade_rank": 0},
            {"eval_time": B + 100, "grade": "unhealthy", "grade_rank": 0},
        ],
        "G-R1": [], "G-R2": [], "G-R3": [], "G-R4": [],
    }
    sample = _gate_sample()
    decisions = evaluate_gates(sample, series, cfg)
    by_id = {d["instance_id"]: d for d in decisions}

    c.check("构造工况-门禁放行：G-R1 等 G-S1(B+50降级) 与 G-A1(拉起即健康)，放行时刻 B+50",
            by_id["G-R1"]["verdict"] == "released"
            and by_id["G-R1"]["released_at"] == B + 50
            and by_id["G-R1"]["release_margin_seconds"] == 50,
            detail=json.dumps({k: by_id["G-R1"][k] for k in ("verdict", "released_at", "reasons")},
                              ensure_ascii=False))
    c.check("构造工况-门禁放行：G-R2 依赖 B+20 达标，放行 B+20",
            by_id["G-R2"]["verdict"] == "released" and by_id["G-R2"]["released_at"] == B + 20,
            detail=str(by_id["G-R2"]["released_at"]))
    c.check("构造工况-超时拦截：G-R4 依赖至截止 B+100 仍不健康，拦截且剩余0",
            by_id["G-R4"]["verdict"] == "blocked"
            and by_id["G-R4"]["wait_remaining_seconds"] == 0
            and "等待时限已耗尽" in by_id["G-R4"]["reasons"][0],
            detail=by_id["G-R4"]["reasons"][0])
    c.check("构造工况-等待中拦截：G-R3 拉起 B+80，截止 B+180，评估 B+100 剩余80s",
            by_id["G-R3"]["verdict"] == "blocked"
            and by_id["G-R3"]["wait_remaining_seconds"] == 80
            and "还剩 80s" in by_id["G-R3"]["reasons"][0],
            detail=by_id["G-R3"]["reasons"][0])

    requests = schedule_handover_requests(sample, decisions)
    by_req = {r["request_id"]: r for r in requests}
    c.check("构造工况-排队结论：Q-01 提交 B+30 早于放行 B+50 -> queued 等待20s",
            by_req["Q-01"]["conclusion"] == "queued"
            and by_req["Q-01"]["queue_until"] == B + 50
            and by_req["Q-01"]["queue_wait_seconds"] == 20,
            detail=by_req["Q-01"]["reason"])
    c.check("构造工况-即时调度：Q-02 提交 B+60 晚于放行 -> scheduled",
            by_req["Q-02"]["conclusion"] == "scheduled"
            and by_req["Q-02"]["assigned_instance"] == "G-R1",
            detail=by_req["Q-02"]["conclusion"])
    c.check("构造工况-拦截请求：Q-03 指向 G-R4，提交时距截止剩60s",
            by_req["Q-03"]["conclusion"] == "blocked"
            and by_req["Q-03"]["wait_remaining_at_submit"] == 60
            and by_req["Q-03"]["assigned_instance"] is None,
            detail=json.dumps(by_req["Q-03"], ensure_ascii=False))
    c.check("构造工况-拦截请求：Q-04 指向等待中 G-R3，提交 B+90 距截止 B+180 剩90s",
            by_req["Q-04"]["conclusion"] == "blocked"
            and by_req["Q-04"]["wait_remaining_at_submit"] == 90,
            detail=str(by_req["Q-04"]["wait_remaining_at_submit"]))
    c.check("构造工况-提交顺序：4 个请求 seq 按提交时刻排序为 Q-01/Q-03/Q-02/Q-04",
            [r["request_id"] for r in requests] == ["Q-01", "Q-03", "Q-02", "Q-04"],
            detail=str([(r["seq"], r["request_id"]) for r in requests]))


# ---------------------------------------------------------------------------
# 两次运行逐字段比对 + 内置种子工况回归
# ---------------------------------------------------------------------------
EXPECTED_SEEDED = {
    "errors": 10,
    "dropped": 9,
    "verdicts": {
        "recv-east-01": "released",
        "recv-west-02": "released",
        "recv-central-05": "released",
        "recv-north-03": "blocked",
        "recv-south-04": "blocked",
        "recv-harbor-06": "blocked",
    },
    "blocked": ["recv-north-03", "recv-south-04", "recv-harbor-06"],
    "released": ["recv-east-01", "recv-west-02", "recv-central-05"],
    "request_counts": {"scheduled": 6, "queued": 3, "blocked": 4, "invalid_target": 0},
    "harbor_remaining": 45,
}


def check_two_runs_and_seeded(c: CheckCollector, seed: int, config_path: str) -> Any:
    tmp = Path(tempfile.mkdtemp(prefix="gsb-verify-"))
    run_a = run_pipeline(
        seed=seed, config=config_path,
        db_path=tmp / "run_a" / "state.db", snapshot_path=tmp / "run_a" / "snapshot.json",
        outdir=tmp / "run_a" / "out", created_at="2026-12-03T08:10:00+08:00",
    )
    run_b = run_pipeline(
        seed=seed, config=config_path,
        db_path=tmp / "run_b" / "state.db", snapshot_path=tmp / "run_b" / "snapshot.json",
        outdir=tmp / "run_b" / "out", created_at="2026-12-03T08:10:00+08:00",
    )
    diffs = diff_fingerprints(decision_fingerprint(run_a), decision_fingerprint(run_b))
    c.check("两次运行逐字段比对：健康分级/拦截清单/可调度集合/窗口/归一/调度完全一致",
            not diffs, detail="; ".join(diffs[:10]) or "fingerprints identical")

    s = run_a.summary
    verdicts = {d["instance_id"]: d["verdict"] for d in run_a.decisions}
    c.check("内置种子工况-门禁裁决与剧本一致（3 放行 / 3 拦截）",
            verdicts == EXPECTED_SEEDED["verdicts"],
            detail=json.dumps(verdicts, ensure_ascii=False))
    c.check("内置种子工况-拦截清单与可调度集合",
            s["blocked_instances"] == EXPECTED_SEEDED["blocked"]
            and s["released_instances"] == EXPECTED_SEEDED["released"]
            and s["schedulable_instances"] == EXPECTED_SEEDED["released"],
            detail=json.dumps(s, ensure_ascii=False))
    c.check("内置种子工况-错误10条/弃用9条/请求结论计数 6调度3排队4拦截",
            len(run_a.errors) == EXPECTED_SEEDED["errors"]
            and len(run_a.dropped) == EXPECTED_SEEDED["dropped"]
            and s["request_conclusion_counts"] == EXPECTED_SEEDED["request_counts"],
            detail=f"errors={len(run_a.errors)} dropped={len(run_a.dropped)} "
                   f"counts={s['request_conclusion_counts']}")
    harbor = next(d for d in run_a.decisions if d["instance_id"] == "recv-harbor-06")
    c.check("内置种子工况-港站实例等待中拦截且剩余时限 45s",
            harbor["verdict"] == "blocked" and harbor["wait_remaining_seconds"] == 45,
            detail=str(harbor["wait_remaining_seconds"]))
    north = next(d for d in run_a.decisions if d["instance_id"] == "recv-north-03")
    c.check("内置种子工况-北站实例因 store-primary 超时拦截（首次达标晚于截止）",
            north["blocking_dependencies"] == ["store-primary"]
            and north["dependencies"][0]["ready_time"] == B + 150
            and north["deadline"] == B + 120,
            detail=json.dumps(north["dependencies"], ensure_ascii=False))
    return run_a, tmp


# ---------------------------------------------------------------------------
# 快照单调递增 + 恢复逐字段一致 + 不变量
# ---------------------------------------------------------------------------
def check_snapshot_recovery(c: CheckCollector, run_a: Any, tmp: Path) -> None:
    db_path = tmp / "snap" / "state.db"
    snap_path = tmp / "snap" / "snapshot.json"
    first = run_pipeline(
        seed=run_a.sample["seed"], config=run_a.config,
        db_path=db_path, snapshot_path=snap_path, outdir=tmp / "snap" / "out1",
        created_at="2026-12-03T08:10:00+08:00",
    )
    restored = restore_latest(db_path, snap_path)
    c.check("快照恢复-最新版本 v1 且不变量全部满足",
            restored["restored_version"] == 1 and not restored["invariant_issues"]
            and restored["snapshot_file_matches_db"] is True,
            detail=json.dumps(restored["invariant_issues"], ensure_ascii=False))
    c.check("快照恢复-恢复快照与首次运行载荷逐字段一致（分级/依赖就绪/裁决/放行集合/请求）",
            restored["payload"] == first.snapshot,
            detail="SQLite 最新快照与本次运行构建的快照载荷完全相等")

    second = run_pipeline(
        seed=run_a.sample["seed"], config=run_a.config,
        db_path=db_path, snapshot_path=snap_path, outdir=tmp / "snap" / "out2",
        created_at="2026-12-03T08:11:00+08:00",
    )
    restored2 = restore_latest(db_path, snap_path)
    c.check("快照版本-再次运行整体替换为 v2，版本单调递增",
            restored2["restored_version"] == 2 and restored2["versions"] == [1, 2],
            detail=str(restored2["versions"]))
    c.check("快照恢复-v2 裁决与第二次运行逐字段一致，且不重复放行/不误拦",
            not restored2["invariant_issues"]
            and restored2["payload"] == second.snapshot
            and restored2["released_instances"] == second.summary["released_instances"]
            and restored2["blocked_instances"] == second.summary["blocked_instances"],
            detail=json.dumps(restored2["invariant_issues"], ensure_ascii=False))

    storage = Storage(db_path)
    monotonic_ok = True
    monotonic_detail = ""
    try:
        try:
            storage.save_snapshot(dict(first.snapshot), created_at="x", seed=42)
            monotonic_ok = False
            monotonic_detail = "v1 重复写入未被拒绝"
        except SnapshotVersionError:
            pass
        try:
            old = dict(second.snapshot)
            old["snapshot_version"] = 2
            storage.save_snapshot(old, created_at="x", seed=42)
            monotonic_ok = False
            monotonic_detail = "v2 重复写入未被拒绝"
        except SnapshotVersionError:
            pass
        new_payload = dict(second.snapshot)
        new_payload["snapshot_version"] = 3
        storage.save_snapshot(new_payload, created_at="2026-12-03T08:12:00+08:00", seed=42)
    finally:
        storage.close()
    c.check("快照版本-旧版本/同版本整体替换被拒绝，新版本 v3 可写入（单调递增校验）",
            monotonic_ok, detail=monotonic_detail or "SnapshotVersionError raised for v1/v2")

    tampered = json.loads(json.dumps(second.snapshot))
    tampered["blocked_instances"].remove("recv-north-03")
    tampered["released_instances"].append("recv-north-03")
    issues = validate_snapshot_invariants(tampered)
    c.check("快照不变量-篡改集合（把拦截实例改为放行）能被检出",
            any("相交" in i or "门禁裁决" in i or "标记" in i for i in issues),
            detail="; ".join(issues))


def run_verify(seed: int = 42, config_path: str | Path | None = None,
               report_path: str | Path | None = None) -> tuple[bool, dict[str, Any]]:
    config_path = config_path or Path(__file__).resolve().parent.parent / "config" / "thresholds.json"
    collector = CheckCollector()
    check_normalization_dialects(collector)
    check_window_and_grading(collector)
    check_threshold_segmentation(collector)
    check_dedup_rules(collector)
    check_gate_and_queue(collector)
    run_a, tmp = check_two_runs_and_seeded(collector, seed, str(config_path))
    check_snapshot_recovery(collector, run_a, tmp)

    report = {
        "seed": seed,
        "config": str(config_path),
        "total": len(collector.results),
        "passed": sum(1 for r in collector.results if r.passed),
        "failed": sum(1 for r in collector.results if not r.passed),
        "checks": [r.__dict__ for r in collector.results],
    }
    if report_path is not None:
        write_json(report_path, report)
    return collector.all_passed, report


def main(argv: list[str] | None = None) -> int:
    import argparse
    parser = argparse.ArgumentParser(description="独立校验入口：确定性比对 + 构造工况复算 + 快照恢复")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--config", default=None)
    parser.add_argument("--report", default=None, help="校验报告 JSON 输出路径")
    args = parser.parse_args(argv)
    root = Path(__file__).resolve().parent.parent
    report_path = args.report or (root / "output" / "verify_report.json")
    ok, report = run_verify(args.seed, args.config, report_path)
    print("=" * 72)
    print("独立校验：构造工况复算 / 两次运行逐字段比对 / 快照恢复")
    print("=" * 72)
    for check in report["checks"]:
        mark = "PASS" if check["passed"] else "FAIL"
        print(f"[{mark}] {check['name']}")
        if not check["passed"] and check["detail"]:
            print(f"        详情: {check['detail'][:500]}")
    print("-" * 72)
    print(f"合计 {report['passed']}/{report['total']} 项通过；报告: {report_path}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
