#!/usr/bin/env python3
"""端到端验收脚本：用人工构造的含重复组与稀有事件样本集跑通接口并逐项核对。

核对项：
A. 清单读取与校验（41 条全有效；坏样本清单跳过码 E_LABEL/E_DIM/E_SAMPLE_ID）；
B. 重复组划分（9 个重复组 + 1 个独立样本；事故大组 12 样本/3 来源；同源强制同组）；
C. 代表样本裁定（完全相同副本组按 sample_id 升序，发票组代表为各来源最小编号）；
D. 权重上限约束（每组回缩后总权重 <= 同事件独立样本上限，超组贴紧上限）；
E. 剔除清单完整（31 条冗余均给出代表编号，代表均在索引中）；
F. 归一化与采样方案（权重和=1；批次长度/频次自洽；同输入+种子逐字节一致）；
G. 错误码（E_THRESH / E_SEED 经流水线与 HTTP 返回）；
H. HTTP 接口（/healthz、/api/v1/analyze 重复提交响应字节一致、幂等回放头）；
I. CLI 子进程两次运行产物逐字节一致。

运行：python3 scripts/acceptance_check.py
退出码 0 表示全部通过。
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from claim_pipeline.errors import BusinessError  # noqa: E402
from claim_pipeline.io_utils import load_json  # noqa: E402
from claim_pipeline.pipeline import analyze  # noqa: E402
from claim_pipeline.server import create_server  # noqa: E402


DIRECT_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class CheckRecorder:
    def __init__(self) -> None:
        self.passed: list[str] = []
        self.failed: list[str] = []
        self.lines: list[str] = []

    def check(self, name: str, condition: bool, detail: str = "") -> None:
        tag = "PASS" if condition else "FAIL"
        line = f"[{tag}] {name}" + (f" -- {detail}" if detail else "")
        print(line)
        self.lines.append(line)
        if condition:
            self.passed.append(name)
        else:
            self.failed.append(name)

    def section(self, title: str) -> None:
        line = f"\n==== {title} ===="
        print(line)
        self.lines.append(line)


def post_json(base: str, payload: dict, timeout: int = 15) -> tuple[int, bytes, dict[str, str]]:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        f"{base}/api/v1/analyze", data=body, headers={"Content-Type": "application/json"}
    )
    try:
        with DIRECT_OPENER.open(req, timeout=timeout) as resp:
            return resp.status, resp.read(), dict(resp.headers)
    except urllib.error.HTTPError as exc:
        body = exc.read()
        headers = dict(exc.headers)
        exc.close()
        return exc.code, body, headers


def main() -> int:
    rec = CheckRecorder()
    os_chdir = Path.cwd()
    import os

    os.chdir(ROOT)
    try:
        manifest = load_json(ROOT / "data" / "samples_claims.json")
        config = load_json(ROOT / "data" / "sampling_config.json")
        result = analyze(manifest, config)

        rec.section("A. 清单读取与校验")
        s = result["summary"]
        rec.check("主样本集 41 条全部有效", s["valid_samples"] == 41 and s["skipped_samples"] == 0,
                  f"valid={s['valid_samples']} skipped={s['skipped_samples']}")
        bad_manifest = load_json(ROOT / "data" / "samples_with_bad_rows.json")
        bad_result = analyze(bad_manifest, config)
        codes = {item["sample_id"]: item["reason_code"] for item in bad_result["skipped_samples"]}
        rec.check("空标签记录 E_LABEL 并跳过", codes.get("BAD-003") == "E_LABEL", str(codes))
        rec.check("维度不一致记录 E_DIM 并跳过", codes.get("BAD-004") == "E_DIM", str(codes))
        rec.check("非法向量记录 E_DIM 并跳过", codes.get("BAD-005") == "E_DIM", str(codes))
        rec.check("缺编号记录跳过且不中断", "BAD-001" in {r["sample_id"] for r in bad_result["dedup_index"]},
                  f"skipped={len(bad_result['skipped_samples'])}")

        rec.section("B. 重复组划分")
        rec.check("9 个重复组 + 1 个独立样本",
                  s["duplicate_group_count"] == 9 and s["independent_sample_count"] == 1,
                  f"dup={s['duplicate_group_count']} indep={s['independent_sample_count']}")
        size_counts = sorted(g["sample_count"] for g in result["duplicate_groups"])
        rec.check("重复组规模分布为 4x6, 12, 2x2",
                  size_counts == [2, 2, 4, 4, 4, 4, 4, 4, 12], str(size_counts))
        acc = next(g for g in result["duplicate_groups"] if g["event_type"] == "accident_certificate")
        rec.check("事故证明大组含 12 样本、3 来源、来源分布各 4",
                  acc["sample_count"] == 12 and acc["source_doc_count"] == 3
                  and [d["sample_count"] for d in acc["source_distribution"]] == [4, 4, 4],
                  json.dumps(acc["source_distribution"], ensure_ascii=False))
        source_group: dict[str, str] = {}
        source_ok = True
        for group in result["all_groups"]:
            for member in group["members"]:
                sid = member["source_doc_id"]
                if sid:
                    if sid in source_group and source_group[sid] != group["group_id"]:
                        source_ok = False
                    source_group[sid] = group["group_id"]
        rec.check("同一来源单证编号始终落在同一组", source_ok, f"覆盖来源 {len(source_group)} 个")
        inv1 = result["duplicate_groups"][0]
        rec.check("首张发票组为 S001-S004 且来源 INV-001",
                  inv1["member_sample_ids"] == ["S001", "S002", "S003", "S004"]
                  and inv1["source_doc_ids"] == ["INV-001"], inv1["group_id"])

        rec.section("C. 代表样本裁定")
        expected_reps = {f"S{i:03d}" for i in (1, 5, 9, 13, 17, 21)}
        invoice_reps = {g["representative_id"] for g in result["duplicate_groups"]
                        if g["event_type"] == "medical_invoice"}
        rec.check("6 个发票组代表均为组内最小编号（完全副本并列裁定）",
                  invoice_reps == expected_reps, str(sorted(invoice_reps)))
        prc = next(g for g in result["duplicate_groups"] if g["event_type"] == "process_record")
        rec.check("流程记录完全副本组代表为 S040", prc["representative_id"] == "S040",
                  prc["representative_id"])
        rep_in_members = all(
            any(m["sample_id"] == g["representative_id"] and m["is_representative"]
                for m in g["members"])
            for g in result["all_groups"]
        )
        rec.check("每个代表都在组内成员明细中且标记正确", rep_in_members)

        rec.section("D. 权重上限约束")
        cap_ok = True
        cap_detail = []
        for summary in result["group_weight_summaries"]:
            group_sum = sum(
                row["capped_weight"] for row in result["weight_table"]
                if row["group_id"] == summary["group_id"]
            )
            if group_sum > summary["cap_limit"] + 1e-9:
                cap_ok = False
            if summary["group_size"] >= 2 and abs(group_sum - summary["cap_limit"]) > 1e-8:
                cap_ok = False
            cap_detail.append(
                f"{summary['group_id']}:sum={group_sum:.6f} cap={summary['cap_limit']:.6f} "
                f"factor={summary['retraction_factor']:.6f} exceeded={summary['cap_exceeded']}"
            )
        rec.check("每组回缩后总权重 <= 同事件独立样本上限（多样本组贴紧上限）", cap_ok,
                  "; ".join(cap_detail[:4]) + " ...")
        norm_sum = sum(row["sampling_weight"] for row in result["dedup_index"])
        rec.check("去重权重归一化总和为 1", abs(norm_sum - 1.0) < 1e-12, f"sum={norm_sum:.12f}")

        rec.section("E. 剔除清单与索引")
        retained = {row["sample_id"] for row in result["dedup_index"]}
        rec.check("去重索引恰 10 行且编号唯一",
                  len(result["dedup_index"]) == 10 and len(retained) == 10)
        rec.check("冗余样本显式剔除 31 条且均给出代表编号",
                  len(result["removed_samples"]) == 31
                  and all(r["representative_id"] in retained for r in result["removed_samples"])
                  and all(r["sample_id"] not in retained for r in result["removed_samples"]),
                  f"removed={len(result['removed_samples'])}")

        rec.section("F. 采样方案与种子一致性")
        plan = result["sampling_plan"]
        freq_sum = sum(plan["sampling_frequency"].values())
        rec.check("采样批次数/批长/频次自洽",
                  plan["num_batches"] == config["num_batches"]
                  and all(len(b["sample_ids"]) == config["batch_size"] for b in plan["batches"])
                  and freq_sum == config["num_batches"] * config["batch_size"],
                  f"draws={plan['total_draws']} freq_sum={freq_sum}")
        rec.check("所有抽中编号均来自去重索引",
                  all(sid in retained for b in plan["batches"] for sid in b["sample_ids"]))
        again = analyze(manifest, config)
        rec.check("同输入+同种子两次分析的采样方案规范化哈希一致",
                  again["sampling_plan"]["plan_sha256"] == plan["plan_sha256"],
                  plan["plan_sha256"][:16])
        rec.check("对比报告标出稀有提升与常见压缩类型",
                  result["comparison_report"]["highlights"]["most_compressed_common_event"]["event_type"]
                  == "medical_invoice"
                  and result["comparison_report"]["highlights"]["most_boosted_rare_event"]["event_type"]
                  == "scene_photo_caption")

        rec.section("G. 业务错误码")
        for config_name, code in [("config_bad_threshold.json", "E_THRESH"),
                                  ("config_missing_seed.json", "E_SEED")]:
            bad_cfg = load_json(ROOT / "data" / config_name)
            try:
                analyze(manifest, bad_cfg)
                rec.check(f"{config_name} 返回 {code}", False, "未抛出异常")
            except BusinessError as exc:
                rec.check(f"{config_name} 返回 {code}", exc.code == code, f"actual={exc.code}")

        rec.section("H. 本地 HTTP 服务（127.0.0.1 回环）")
        server = create_server("127.0.0.1", 0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            port = server.server_address[1]
            base = f"http://127.0.0.1:{port}"
            with DIRECT_OPENER.open(f"{base}/healthz", timeout=5) as resp:
                health = json.loads(resp.read().decode("utf-8"))
            rec.check("GET /healthz 正常", health.get("ok") is True)
            payload = {"manifest_path": "data/samples_claims.json",
                       "config_path": "data/sampling_config.json"}
            status1, bytes1, headers1 = post_json(base, payload)
            status2, bytes2, headers2 = post_json(base, payload)
            rec.check("POST /api/v1/analyze 首次 200", status1 == 200, f"status={status1}")
            rec.check("同一请求重复提交响应字节完全一致", bytes1 == bytes2,
                      f"len={len(bytes1)}")
            rec.check("第二次提交命中幂等回放", headers2.get("X-Idempotent-Replay") == "true",
                      headers2.get("X-Idempotent-Replay", ""))
            h_status, h_bytes, _ = post_json(base,
                                              {"manifest_path": "data/samples_claims.json",
                                               "config_path": "data/config_bad_threshold.json"})
            h_err = json.loads(h_bytes.decode("utf-8"))
            rec.check("HTTP 阈值越界返回 E_THRESH 且状态 400",
                      h_status == 400 and h_err.get("error_code") == "E_THRESH",
                      f"status={h_status} code={h_err.get('error_code')}")
            s_status, s_bytes, _ = post_json(base,
                                              {"manifest_path": "data/samples_claims.json",
                                               "config_path": "data/config_missing_seed.json"})
            s_err = json.loads(s_bytes.decode("utf-8"))
            rec.check("HTTP 种子缺失返回 E_SEED 且状态 400",
                      s_status == 400 and s_err.get("error_code") == "E_SEED",
                      f"status={s_status} code={s_err.get('error_code')}")
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

        rec.section("I. CLI 子进程逐字节复现")
        with tempfile.TemporaryDirectory(prefix="claim_accept_a_") as dir_a, \
                tempfile.TemporaryDirectory(prefix="claim_accept_b_") as dir_b:
            cmd = [sys.executable, "-m", "claim_pipeline.cli", "run",
                   "-m", "data/samples_claims.json", "-c", "data/sampling_config.json"]
            r_a = subprocess.run(cmd + ["-o", dir_a], cwd=ROOT, capture_output=True, text=True)
            r_b = subprocess.run(cmd + ["-o", dir_b], cwd=ROOT, capture_output=True, text=True)
            rec.check("CLI 两次运行退出码均为 0", r_a.returncode == 0 and r_b.returncode == 0,
                      r_a.stderr[-300:])
            plan_a = (Path(dir_a) / "sampling_plan.json").read_bytes()
            plan_b = (Path(dir_b) / "sampling_plan.json").read_bytes()
            rec.check("CLI 两次产出 sampling_plan.json 逐字节一致", plan_a == plan_b)
            res_a = (Path(dir_a) / "result.json").read_bytes()
            res_b = (Path(dir_b) / "result.json").read_bytes()
            rec.check("CLI 两次产出 result.json 逐字节一致", res_a == res_b)
            # 坏样本清单经 CLI 也应成功并落盘跳过记录
            bad_dir = Path(tempfile.mkdtemp(prefix="claim_accept_bad_"))
            r_bad = subprocess.run(
                [sys.executable, "-m", "claim_pipeline.cli", "run",
                 "-m", "data/samples_with_bad_rows.json", "-c", "data/sampling_config.json",
                 "-o", str(bad_dir)],
                cwd=ROOT, capture_output=True, text=True,
            )
            skipped = json.loads((bad_dir / "skipped_samples.json").read_text(encoding="utf-8"))
            rec.check("CLI 处理坏样本清单成功且记录 4 条跳过",
                      r_bad.returncode == 0 and len(skipped) == 4,
                      f"rc={r_bad.returncode} skipped={len(skipped)}")

    finally:
        os.chdir(os_chdir)

    rec.section("验收结论")
    summary_line = f"通过 {len(rec.passed)} 项，失败 {len(rec.failed)} 项"
    print(summary_line)
    report_path = ROOT / "output" / "acceptance_report.txt"
    report_path.parent.mkdir(exist_ok=True)
    report_path.write_text("\n".join(rec.lines + [summary_line]) + "\n", encoding="utf-8")
    print(f"验收记录已写入: {report_path}")
    return 0 if not rec.failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
