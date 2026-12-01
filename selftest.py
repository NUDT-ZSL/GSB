#!/usr/bin/env python3
"""验收自测（仅标准库）。

覆盖任务验收口径：
1. 人工构造请求三区间真值：逐段核对 排队/计算/通信 整数毫秒与“和=总延迟”，
   并对注入的不一致样本核对差额与标记、且内核不静默改值；
2. 显存配额边界样本：峰值恰好等于配额、严格超过配额的标记、超限时刻与幅度；
3. 通信突增窗：比值阈值判定、突增窗与窗内通信等待模型的关联（含负样本）；
4. 排序稳定性：完成时刻+请求标识排序、模型/设备汇总同键字典序；
5. 建议证据行：覆盖全部被标记模型与设备、不覆盖未标记对象、证据标识可追溯；
6. SQLite 持久化后重载重建，canonical 字节与 SHA256 摘要首次输出逐字节一致；
7. 固定种子两次生成的数据集与结果束 canonical 字节一致；
8. 端到端流水线写入临时目录并完成重载校验。

运行：python3 selftest.py        （或 python3 main.py selftest）
"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from attribution.generator import DEFAULT_SEED, build_handcrafted_fixture, generate_dataset  # noqa: E402
from attribution.kernel import (  # noqa: E402
    build_analysis,
    canonical_bytes,
    canonical_checksum,
)
from attribution.pipeline import run_pipeline  # noqa: E402
from attribution import storage  # noqa: E402

FIXTURE_POLICY = {
    "surge_ratio_threshold": 1.8,
    "model_qc_bottleneck_ms": 2000,
    "device_total_bottleneck_ms": 5000,
}


class Checker:
    def __init__(self) -> None:
        self.passed = 0
        self.failures: list[tuple[str, str]] = []

    def check(self, name: str, condition: bool, detail: str = "") -> None:
        if condition:
            self.passed += 1
            print(f"  PASS  {name}")
        else:
            self.failures.append((name, detail))
            print(f"  FAIL  {name} :: {detail}")

    def eq(self, name: str, actual, expected) -> None:
        self.check(name, actual == expected, f"actual={actual!r} expected={expected!r}")


def test_three_segment_truth(c: Checker) -> dict:
    print("\n[1] 人工构造三区间真值核对")
    ds = build_handcrafted_fixture()
    bundle = build_analysis(ds, FIXTURE_POLICY)
    dec = {d["request_id"]: d for d in bundle["decompositions"]}

    truth = {
        "R-T1": (3000, 1000, 4000, 8000, True),
        "R-T2": (1000, 1000, 6000, 8000, True),
        "R-T3": (1000, 800, 2500, 4300, True),
        "R-T4": (200, 600, 500, 1300, True),
        "R-T6": (1200, 800, 1000, 3000, True),
    }
    for request_id, (q, comp, comm, total, consistent) in truth.items():
        d = dec[request_id]
        c.eq(f"{request_id} 排队={q}", d["queue_ms"], q)
        c.eq(f"{request_id} 计算={comp}", d["compute_ms"], comp)
        c.eq(f"{request_id} 通信={comm}", d["comm_ms"], comm)
        c.eq(f"{request_id} 总延迟={total}", d["total_latency_ms"], total)
        c.eq(f"{request_id} 三段和=总延迟", d["segment_sum_ms"], total)
        c.eq(f"{request_id} 差额=0", d["delta_ms"], 0)
        c.eq(f"{request_id} 一致性标记", d["consistent"], consistent)
        c.check(f"{request_id} 时长均为非负整数",
                all(isinstance(d[k], int) and d[k] >= 0
                    for k in ("queue_ms", "compute_ms", "comm_ms")))

    r5 = dec["R-T5"]
    c.eq("R-T5 排队=500", r5["queue_ms"], 500)
    c.eq("R-T5 计算=700", r5["compute_ms"], 700)
    c.eq("R-T5 通信=300", r5["comm_ms"], 300)
    c.eq("R-T5 三段和=1500", r5["segment_sum_ms"], 1500)
    c.eq("R-T5 记录总延迟=1600", r5["total_latency_ms"], 1600)
    c.eq("R-T5 差额=seg_sum-total=-100", r5["delta_ms"], -100)
    c.eq("R-T5 被标记不一致", r5["consistent"], False)
    c.check("R-T5 写出区间明细与差额说明", bool(r5["inconsistency_reason"]))
    c.eq("不一致清单包含 R-T5",
         [i["request_id"] for i in bundle["inconsistent_requests"]], ["R-T5"])
    # 内核不得静默修正：原始请求记录与分解段值保持人工真值
    raw_r5 = next(r for r in ds["requests"] if r["request_id"] == "R-T5")
    c.eq("原始 R-T5 记录总延迟未被改写", raw_r5["total_latency_ms"], 1600)
    c.eq("R-T5 分解段值未被修正（仍为 500/700/300）",
         (r5["queue_ms"], r5["compute_ms"], r5["comm_ms"]), (500, 700, 300))

    order = [d["request_id"] for d in bundle["decompositions"]]
    c.eq("按完成时刻稳定排序", order,
         ["R-T4", "R-T1", "R-T3", "R-T2", "R-T5", "R-T6"])
    c.eq("区间序号连续编号",
         [d["interval_id"] for d in bundle["decompositions"]],
         ["IVL-00001", "IVL-00002", "IVL-00003", "IVL-00004",
          "IVL-00005", "IVL-00006"])
    r1 = dec["R-T1"]
    c.eq("R-T1 切分依据时间片序号", r1["slice_seq"], 1)
    c.eq("R-T1 设备占用证据行", r1["evidence_id"], "OCC-TEST-01")
    c.eq("R-T1 时间片标签", r1["slice_label"], "DEV-TEST-A#S01")
    return bundle


def test_memory_boundaries(c: Checker, bundle: dict) -> None:
    print("\n[2] 显存配额边界样本")
    markers = {m["model_id"]: m for m in bundle["memory_markers"]}
    c.eq("边界标记模型集合", sorted(markers), ["M-TEST-X", "M-TEST-Y"])
    x = markers["M-TEST-X"]
    c.eq("X 边界类型=恰好等于", x["boundary"], "EQUAL_QUOTA")
    c.eq("X 峰值=配额=10000", (x["peak_mb"], x["quota_mb"]), (10000, 10000))
    c.eq("X 超限幅度=0", x["overage_mb"], 0)
    c.eq("X 超限逻辑时刻=50000", x["over_time_ms"], 50000)
    c.eq("X 峰值样本行", x["sample_id"], "MEMS-TX-01")
    y = markers["M-TEST-Y"]
    c.eq("Y 边界类型=严格超过", y["boundary"], "STRICT_EXCEED")
    c.eq("Y 峰值6200/配额5000", (y["peak_mb"], y["quota_mb"]), (6200, 5000))
    c.eq("Y 超限幅度=+1200", y["overage_mb"], 1200)
    c.eq("Y 超限逻辑时刻=52000", y["over_time_ms"], 52000)
    c.eq("Y 峰值样本行", y["sample_id"], "MEMS-TY-01")
    # 未越界模型不得出现在清单
    c.check("M-TEST-Z/Q 未被误标",
            "M-TEST-Z" not in markers and "M-TEST-Q" not in markers)


def test_comm_surge(c: Checker, bundle: dict) -> None:
    print("\n[3] 通信突增窗识别与模型关联")
    hotspots = bundle["comm_hotspots"]
    c.eq("突增窗数量=1", len(hotspots), 1)
    h = hotspots[0]
    c.eq("突增窗标识", h["window_id"], "TW3")
    c.eq("前窗标识", h["prev_window_id"], "TW2")
    c.eq("比值=400/110≈3.6364", h["ratio"], round(400 / 110, 4))
    c.check("比值达到阈值 1.8", h["ratio"] >= 1.8)
    c.eq("关联模型（字典序）", h["associated_model_ids"],
         ["M-TEST-X", "M-TEST-Y"])
    c.check("负样本 M-TEST-Z 未关联", "M-TEST-Z" not in h["associated_model_ids"])
    c.check("负样本 M-TEST-Q 未关联", "M-TEST-Q" not in h["associated_model_ids"])
    c.eq("关联请求集合", sorted(h["associated_request_ids"]),
         ["R-T1", "R-T2", "R-T3"])
    c.check("R-T4（通信在 TW1）不关联", "R-T4" not in h["associated_request_ids"])
    c.check("R-T6（通信在 60s 后）不关联", "R-T6" not in h["associated_request_ids"])
    c.check("热点携带链路证据行", bool(h["comm_record_ids"]), )
    c.eq("热点证据引用", h["evidence_ref"], "COMM:TW3")


def test_rankings_and_ties(c: Checker) -> None:
    print("\n[4] 维度汇总排序与同键字典序")
    ds = build_handcrafted_fixture()
    bundle = build_analysis(ds, FIXTURE_POLICY)
    c.eq("模型排序（qc 降序）",
         [r["model_id"] for r in bundle["model_summary"]],
         ["M-TEST-X", "M-TEST-Y", "M-TEST-Q", "M-TEST-Z"])
    x_row = bundle["model_summary"][0]
    c.eq("X 排队+通信=14800", x_row["queue_comm_ms"], 14800)
    c.eq("模型瓶颈标记集合",
         sorted(r["model_id"] for r in bundle["model_summary"] if r["bottleneck"]),
         ["M-TEST-Q", "M-TEST-X", "M-TEST-Y"])
    c.eq("设备排序（三段合计降序）",
         [r["device_id"] for r in bundle["device_summary"]],
         ["DEV-TEST-A", "DEV-TEST-B", "DEV-TEST-C"])
    dev = {r["device_id"]: r for r in bundle["device_summary"]}
    c.eq("DEV-TEST-A 三段合计=18800", dev["DEV-TEST-A"]["total_three_segment_ms"], 18800)
    c.eq("DEV-TEST-B 因承载超配额模型被标记", dev["DEV-TEST-B"]["bottleneck"], True)
    c.eq("DEV-TEST-C 未被标记", dev["DEV-TEST-C"]["bottleneck"], False)

    # 人工构造同键数据，验证字典序兜底（模型与设备两个维度）
    tie_ds = {
        "seed": 1, "window_ms": 10000, "generator": "tie-test",
        "devices": [
            {"device_id": "DEV-Z", "node_id": "n", "gpu_model": "g",
             "mem_quota_mb": 1000, "compute_tflops": 1},
            {"device_id": "DEV-A", "node_id": "n", "gpu_model": "g",
             "mem_quota_mb": 1000, "compute_tflops": 1},
        ],
        "models": [
            {"model_id": "MODEL-Z", "device_id": "DEV-Z", "model_kind": "z", "pressure": ""},
            {"model_id": "MODEL-A", "device_id": "DEV-A", "model_kind": "a", "pressure": ""},
        ],
        "time_slices": [
            {"slice_id": "S1", "evidence_id": "E1", "slice_seq": 1,
             "device_slice_seq": 1, "slice_label": "DEV-Z#S01", "batch_id": "B1",
             "model_id": "MODEL-Z", "device_id": "DEV-Z", "start_ms": 1000,
             "end_ms": 1100, "compute_ms": 100, "molecule_count": 1},
            {"slice_id": "S2", "evidence_id": "E2", "slice_seq": 2,
             "device_slice_seq": 1, "slice_label": "DEV-A#S01", "batch_id": "B2",
             "model_id": "MODEL-A", "device_id": "DEV-A", "start_ms": 2000,
             "end_ms": 2100, "compute_ms": 100, "molecule_count": 1},
        ],
        "requests": [
            {"request_id": "Q1", "model_id": "MODEL-Z", "device_id": "DEV-Z",
             "batch_id": "S1", "batch_size": 1, "arrival_ms": 0,
             "completion_ms": 1200, "total_latency_ms": 1200, "latency_log_delta_ms": 0},
            {"request_id": "Q2", "model_id": "MODEL-A", "device_id": "DEV-A",
             "batch_id": "S2", "batch_size": 1, "arrival_ms": 1000,
             "completion_ms": 2200, "total_latency_ms": 1200, "latency_log_delta_ms": 0},
        ],
        "mem_samples": [], "comm_windows": [], "comm_records": [],
    }
    tie_bundle = build_analysis(tie_ds, {
        "surge_ratio_threshold": 1.8,
        "model_qc_bottleneck_ms": 10**9,
        "device_total_bottleneck_ms": 10**9,
    })
    c.eq("模型同键按标识字典序",
         [r["model_id"] for r in tie_bundle["model_summary"]],
         ["MODEL-A", "MODEL-Z"])
    c.eq("设备同键按标识字典序",
         [r["device_id"] for r in tie_bundle["device_summary"]],
         ["DEV-A", "DEV-Z"])

    # 同完成时刻按请求标识稳定排序（输入顺序故意颠倒）
    order_ds = json.loads(json.dumps(tie_ds))
    order_ds["requests"] = [
        dict(order_ds["requests"][1], request_id="REQ-B",
             arrival_ms=0, completion_ms=5000, total_latency_ms=4100,
             batch_id="S1"),
        dict(order_ds["requests"][0], request_id="REQ-A",
             arrival_ms=0, completion_ms=5000, total_latency_ms=4100,
             batch_id="S2"),
    ]
    # 让两段几何与 total 一致：S1 [1000,1100]，arrival 0 -> queue1000；
    # completion 5000 -> comm=3900；sum=1000+100+3900=5000，故 total 应为 5000。
    for req in order_ds["requests"]:
        req["total_latency_ms"] = 5000
    order_bundle = build_analysis(order_ds, {
        "surge_ratio_threshold": 1.8,
        "model_qc_bottleneck_ms": 10**9,
        "device_total_bottleneck_ms": 10**9,
    })
    c.eq("同完成时刻按请求标识排序",
         [d["request_id"] for d in order_bundle["decompositions"]],
         ["REQ-A", "REQ-B"])


def test_recommendations(c: Checker, bundle: dict) -> None:
    print("\n[5] 建议生成、证据行与覆盖完整性")
    cov = bundle["coverage"]
    c.eq("覆盖完整", cov["complete"], True)
    c.eq("被标记模型集合", cov["marked_model_ids"],
         ["M-TEST-Q", "M-TEST-X", "M-TEST-Y"])
    c.eq("已建议模型集合", cov["recommended_model_ids"],
         ["M-TEST-Q", "M-TEST-X", "M-TEST-Y"])
    c.eq("模型遗漏为空", cov["missing_model_ids"], [])
    c.eq("被标记设备集合", cov["marked_device_ids"],
         ["DEV-TEST-A", "DEV-TEST-B"])
    c.eq("已建议设备集合", cov["recommended_device_ids"],
         ["DEV-TEST-A", "DEV-TEST-B"])
    c.eq("设备遗漏为空", cov["missing_device_ids"], [])

    recs = {r["rec_id"]: r for r in bundle["recommendations"]}
    c.eq("建议条数=5（3 模型 + 2 设备）", len(bundle["recommendations"]), 5)
    c.check("未对未标记的 M-TEST-Z 生成建议",
            all(r["subject_id"] != "M-TEST-Z" for r in bundle["recommendations"]))
    c.check("未对未标记的 DEV-TEST-C 生成迁移建议",
            all(not (r["subject_type"] == "device" and r["subject_id"] == "DEV-TEST-C")
                for r in bundle["recommendations"]))

    rx = recs["REC-QUOTA-M-TEST-X"]
    c.eq("X 动作=缩减配额", rx["action"], "REDUCE_CONCURRENCY_QUOTA")
    c.check("X 建议依据提及恰好等于配额", "恰好等于" in rx["rationale"])
    c.check("X 证据含超限时刻标识", "MEM:MEMS-TX-01@50000ms" in rx["evidence_refs"])
    c.check("X 证据含请求区间序号", "IVL:IVL-00002" in rx["evidence_refs"])
    c.check("X 证据含设备占用证据行", "EVID:OCC-TEST-01" in rx["evidence_refs"])

    ry = recs["REC-QUOTA-M-TEST-Y"]
    c.check("Y 依据提及严格超过配额与幅度",
            "严格超过" in ry["rationale"] and "+1200" in ry["rationale"])
    c.check("Y 证据含超限时刻标识", "MEM:MEMS-TY-01@52000ms" in ry["evidence_refs"])
    c.check("Y 证据含突增窗序号", "COMM:TW3" in ry["evidence_refs"])
    # 公式：min(50, max(10, ceil(overage/quota*100) + 5)) = ceil(24)+5 = 29
    c.eq("Y 建议下调比例=29%", ry["suggested_reduction_pct"], 29)

    rq = recs["REC-QUOTA-M-TEST-Q"]
    c.eq("Q 走纯瓶颈配额分支（下调10%）", rq["suggested_reduction_pct"], 10)
    c.check("Q 证据含 R-T6 区间序号 IVL-00006",
            "IVL:IVL-00006" in rq["evidence_refs"])
    c.check("Q 证据含时间片证据行 OCC-TEST-05",
            "EVID:OCC-TEST-05" in rq["evidence_refs"])

    ma = recs["REC-MIGRATE-DEV-TEST-A"]
    c.eq("A 动作=迁移设备", ma["action"], "MIGRATE_DEVICE")
    c.eq("A 迁移目标=DEV-TEST-C（唯一满足 X 峰值 10000 的候选）",
         ma["target_device_id"], "DEV-TEST-C")
    c.eq("A 主因模型=M-TEST-X", ma["primary_model_id"], "M-TEST-X")
    c.check("A 证据含 Top 请求 R-T1 区间", "IVL:IVL-00002" in ma["evidence_refs"])
    c.check("A 证据含占用证据行", "EVID:OCC-TEST-01" in ma["evidence_refs"])

    mb = recs["REC-MIGRATE-DEV-TEST-B"]
    c.eq("B 主因模型=M-TEST-Y", mb["primary_model_id"], "M-TEST-Y")
    c.eq("B 迁移目标=DEV-TEST-C（余量 13800 最大）",
         mb["target_device_id"], "DEV-TEST-C")
    c.check("B 证据含显存超限时刻", "MEM:MEMS-TY-01@52000ms" in mb["evidence_refs"])
    c.check("B 证据含 R-T3 区间 IVL-00003", "IVL:IVL-00003" in mb["evidence_refs"])

    # 每条建议都必须有非空证据行标识，且四类证据前缀都被使用
    prefixes = set()
    for rec in bundle["recommendations"]:
        c.check(f"{rec['rec_id']} 至少一条证据行", len(rec["evidence_refs"]) >= 1)
        c.check(f"{rec['rec_id']} 证据无重复",
                len(rec["evidence_refs"]) == len(set(rec["evidence_refs"])))
        for ref in rec["evidence_refs"]:
            prefixes.add(ref.split(":", 1)[0])
    c.check("证据标识覆盖 IVL/EVID/MEM/COMM 四类",
            {"IVL", "EVID", "MEM", "COMM"} <= prefixes, f"prefixes={sorted(prefixes)}")

    # 统一标记与建议主体一致：所有 model/device 标记主体都有建议
    marker_subjects = {(m["subject_type"], m["subject_id"]) for m in bundle["markers"]
                       if m["subject_type"] in ("model", "device")}
    rec_subjects = {(r["subject_type"], r["subject_id"]) for r in bundle["recommendations"]}
    c.check("每个模型/设备标记都有对应建议", marker_subjects <= rec_subjects,
            f"missing={sorted(marker_subjects - rec_subjects)}")


def test_sqlite_reload_and_lookup(c: Checker, bundle: dict) -> None:
    print("\n[6] SQLite 持久化、回查与重载逐字节一致")
    ds = build_handcrafted_fixture()
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "acceptance.db"
        storage.write_all(db_path, ds, bundle)

        reloaded = storage.load_bundle(db_path)
        c.eq("重载后 canonical 字节逐字节一致",
             canonical_bytes(reloaded), canonical_bytes(bundle))
        c.eq("重载后 SHA256 摘要一致",
             canonical_checksum(reloaded), canonical_checksum(bundle))

        detail = storage.get_request_detail(db_path, "R-T1")
        c.check("按请求标识回查非空", detail is not None)
        c.eq("回查 R-T1 排队时长", detail["decomposition"]["queue_ms"], 3000)
        c.eq("回查 R-T1 区间序号", detail["decomposition"]["interval_id"], "IVL-00002")
        c.eq("回查 R-T1 证据行 OCC-TEST-01",
             detail["time_slice_evidence"]["evidence_id"], "OCC-TEST-01")
        c.eq("回查 R-T1 时间片序号", detail["time_slice_evidence"]["slice_seq"], 1)
        c.check("不存在请求返回 None",
                storage.get_request_detail(db_path, "NO-SUCH-REQ") is None)

        model_detail = storage.get_model_detail(db_path, "M-TEST-X")
        c.check("按模型标识回查非空", model_detail is not None)
        c.eq("X 回查区间分解数=3（R-T1/R-T2/R-T5）",
             len(model_detail["decompositions"]), 3)
        c.eq("X 回查显存标记边界",
             model_detail["memory_markers"][0]["boundary"], "EQUAL_QUOTA")
        c.eq("X 回查热点窗",
             [h["window_id"] for h in model_detail["comm_hotspots"]], ["TW3"])
        c.eq("X 回查建议数=1", len(model_detail["recommendations"]), 1)
        c.check("不存在模型返回 None",
                storage.get_model_detail(db_path, "M-NOPE") is None)

        import sqlite3
        conn = sqlite3.connect(db_path)
        tables = [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
        for table in ("requests", "decompositions", "model_summary", "device_summary",
                      "memory_markers", "comm_hotspots", "recommendations",
                      "recommendation_evidence", "hotspot_models"):
            c.check(f"SQLite 含表 {table}", table in tables)
        c.eq("decompositions 行数=6",
             conn.execute("SELECT COUNT(*) FROM decompositions").fetchone()[0], 6)
        c.eq("recommendation_evidence 行数>0",
             conn.execute("SELECT COUNT(*) FROM recommendation_evidence").fetchone()[0] > 0, True)
        conn.close()


def test_seed_determinism_and_pipeline(c: Checker) -> None:
    print("\n[7] 固定种子可重复与端到端流水线")
    ds1 = generate_dataset(DEFAULT_SEED)
    ds2 = generate_dataset(DEFAULT_SEED)
    c.eq("同种子数据集 canonical 字节一致",
         canonical_bytes(ds1), canonical_bytes(ds2))
    b1 = build_analysis(ds1)
    b2 = build_analysis(ds2)
    c.eq("同种子结果束校验值一致",
         canonical_checksum(b1), canonical_checksum(b2))

    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        result = run_pipeline(
            seed=DEFAULT_SEED,
            db_path=tmp_path / "run" / "attribution.db",
            out_dir=tmp_path / "run" / "output",
        )
        rc = result["reload_check"]
        c.eq("流水线重载校验 checksum_match", rc["checksum_match"], True)
        c.eq("流水线重载 canonical 逐字节一致",
             rc["canonical_bytes_identical"], True)
        canonical_first = (tmp_path / "run" / "output" / "canonical_bundle.json").read_bytes()
        canonical_reload = (tmp_path / "run" / "output" / "canonical_bundle.reloaded.json").read_bytes()
        c.eq("canonical 首次/重载文件字节相同", canonical_first, canonical_reload)
        verification = json.loads(
            (tmp_path / "run" / "output" / "reload_verification.json").read_text(encoding="utf-8"))
        c.eq("reload_verification.json 记录一致",
             verification["canonical_bytes_identical"], True)
        c.check("报告 Markdown 已生成",
                (tmp_path / "run" / "output" / "attribution_report.md").exists())
        c.check("校验值文件已生成",
                (tmp_path / "run" / "output" / "summary_checksum.txt").exists())

        # 第二次运行到同一目录（重建库）仍得到同一校验值
        result2 = run_pipeline(
            seed=DEFAULT_SEED,
            db_path=tmp_path / "run" / "attribution.db",
            out_dir=tmp_path / "run" / "output",
        )
        c.eq("重复运行摘要校验值不变",
             result["bundle"] and result["reload_check"]["first_checksum"],
             result2["reload_check"]["first_checksum"])


def test_seed_scenario_markers(c: Checker) -> None:
    print("\n[8] 固定种子主场景的锚点标记与建议（端到端真值回归）")
    ds = generate_dataset(DEFAULT_SEED)
    b = build_analysis(ds)  # 使用内核默认策略阈值
    c.eq("主场景计数",
         (b["counts"]["devices"], b["counts"]["models"], b["counts"]["time_slices"],
          b["counts"]["requests"], b["counts"]["mem_samples"], b["counts"]["comm_windows"],
          b["counts"]["comm_records"]),
         (5, 5, 28, 111, 45, 14, 84))
    c.eq("一致请求数=109、不一致=2",
         (sum(1 for d in b["decompositions"] if d["consistent"]),
          b["counts"]["inconsistent_requests"]), (109, 2))

    mem = {m["model_id"]: m for m in b["memory_markers"]}
    c.eq("主场景显存标记模型", sorted(mem),
         ["MODEL-ALPHA", "MODEL-BETA", "MODEL-DELTA"])
    c.eq("ALPHA 恰好等于配额",
         (mem["MODEL-ALPHA"]["boundary"], mem["MODEL-ALPHA"]["peak_mb"],
          mem["MODEL-ALPHA"]["quota_mb"], mem["MODEL-ALPHA"]["overage_mb"],
          mem["MODEL-ALPHA"]["over_time_ms"], mem["MODEL-ALPHA"]["sample_id"]),
         ("EQUAL_QUOTA", 24000, 24000, 0, 63500, "MEMS-M01-05"))
    c.eq("BETA 严格超配额",
         (mem["MODEL-BETA"]["boundary"], mem["MODEL-BETA"]["overage_mb"],
          mem["MODEL-BETA"]["over_time_ms"]),
         ("STRICT_EXCEED", 2432, 72400))
    c.eq("DELTA 严格超配额",
         (mem["MODEL-DELTA"]["boundary"], mem["MODEL-DELTA"]["overage_mb"],
          mem["MODEL-DELTA"]["over_time_ms"]),
         ("STRICT_EXCEED", 1216, 77800))

    hot = {h["window_id"]: h for h in b["comm_hotspots"]}
    c.eq("主场景突增窗", sorted(hot), ["COMM-W07", "COMM-W11"])
    c.eq("W07 比值", hot["COMM-W07"]["ratio"], 2.3415)
    c.eq("W07 关联模型", hot["COMM-W07"]["associated_model_ids"],
         ["MODEL-ALPHA", "MODEL-BETA", "MODEL-DELTA", "MODEL-EPSILON"])
    c.eq("W11 比值", hot["COMM-W11"]["ratio"], 1.907)
    c.eq("W11 关联模型", hot["COMM-W11"]["associated_model_ids"],
         ["MODEL-EPSILON", "MODEL-GAMMA"])

    c.eq("不一致请求与差额（按区间序号）",
         [(i["request_id"], i["delta_ms"]) for i in b["inconsistent_requests"]],
         [("REQ-00009", -41), ("REQ-00016", 57)])

    c.eq("模型汇总稳定排序",
         [r["model_id"] for r in b["model_summary"]],
         ["MODEL-BETA", "MODEL-DELTA", "MODEL-ALPHA",
          "MODEL-GAMMA", "MODEL-EPSILON"])
    c.eq("设备汇总稳定排序",
         [r["device_id"] for r in b["device_summary"]],
         ["GPU-A0", "GPU-A1", "GPU-B1", "GPU-B0", "GPU-C0"])

    cov = b["coverage"]
    c.eq("主场景覆盖完整", cov["complete"], True)
    c.eq("主场景被标记设备", cov["marked_device_ids"],
         ["GPU-A0", "GPU-A1", "GPU-B1"])
    migration_targets = {r["subject_id"]: r["target_device_id"]
                         for r in b["recommendations"] if r["action"] == "MIGRATE_DEVICE"}
    c.eq("迁移建议目标均为富余设备 GPU-C0", migration_targets,
         {"GPU-A0": "GPU-C0", "GPU-A1": "GPU-C0", "GPU-B1": "GPU-C0"})
    for rec in b["recommendations"]:
        c.check(f"主场景建议 {rec['rec_id']} 证据非空且无重复",
                bool(rec["evidence_refs"])
                and len(rec["evidence_refs"]) == len(set(rec["evidence_refs"])))


def main() -> int:
    print("=" * 72)
    print("归因内核验收自测（人工构造真值 + 固定种子 + SQLite 重载）")
    print("=" * 72)
    c = Checker()
    bundle = test_three_segment_truth(c)
    test_memory_boundaries(c, bundle)
    test_comm_surge(c, bundle)
    test_rankings_and_ties(c)
    test_recommendations(c, bundle)
    test_sqlite_reload_and_lookup(c, bundle)
    test_seed_determinism_and_pipeline(c)
    test_seed_scenario_markers(c)

    print("\n" + "=" * 72)
    if c.failures:
        print(f"自测失败：{c.passed} 项通过，{len(c.failures)} 项失败")
        for name, detail in c.failures:
            print(f"  - {name}: {detail}")
        return 1
    print(f"自测全部通过：{c.passed} 项断言")
    print("=" * 72)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
