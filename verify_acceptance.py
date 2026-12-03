#!/usr/bin/env python3
"""独立验收脚本：逐项核对任务 1-8 的交付与数值一致性。

用法：
    python3 verify_acceptance.py            # 会先以 accept_verify_main 运行两次 CLI
    python3 verify_acceptance.py --skip-run  # 不重跑 CLI，直接核对已有 accept_verify_main

核对内容：
  A. 环境与目录/配置；配置非法/缺字段的业务错误码与运行记录保留；同配置跨进程可复现。
  B. 固定种子合成可复现；保存的 FP32 参考与独立 float32 matmul 逐元素一致。
  C. 用验收脚本自己重写的逐块对称量化 + int64 分块乘复算主路径得分与排序。
  D. 误差报告/超容差清单与逐元素重算一致；饱和事件记录与原始码越界重算一致。
  E. 缩放参数表/合并表与独立极值复算一致，scale_audit 全部匹配。
  F. 排序逆序对与三因归因标签用独立规则复算，与 displacement_attribution 一致；
     且 close_scores / merge_loss / saturation 三类在整包产物中均有真实案例。
  G. 扫描对比表指标可由各 combo 得分重算；同粒度不同 block_size 得分逐元素相同；
     推荐 winner 可由 CSV + 配置权重复算一致，短名单按粒度最优。
  H. 饱和压力诊断事件/归因可独立复算，且饱和归因均满足“去截断恢复 FP 次序”。

退出码 0 全部通过；否则非 0。
"""

from __future__ import annotations

import csv
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

for _v in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS",
           "NUMEXPR_NUM_THREADS"):
    os.environ.setdefault(_v, "1")

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402

from pottery_quant.config import load_config, validate_config  # noqa: E402
from pottery_quant.errors import BusinessError  # noqa: E402
from pottery_quant.synthetic import generate_matrices  # noqa: E402

RUN_ID = "accept_verify_main"
CONFIG_PATH = ROOT / "config" / "quant_match.json"
OUTPUT_ROOT = ROOT / "output" / "runs"
RUN_DIR = OUTPUT_ROOT / RUN_ID

CHECKS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> bool:
    CHECKS.append((name, bool(ok), detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" -- {detail}" if detail else ""))
    return bool(ok)


def load_json(p: Path):
    with p.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def hash_run_artifacts(run_dir: Path) -> dict[str, str]:
    """对运行产物做内容指纹。

    .npy/.npz 为二进制数值产物，按原始字节哈希（要求逐字节可复现）；
    JSON/CSV 为报告产物，递归剔除墙钟计时字段 elapsed_ms/finished_at 后规范化哈希，
    因为计时是测量值，允许随进程波动，而所有业务数值必须可复现。
    """
    def canonical_bytes(p: Path) -> bytes:
        if p.suffix in (".npy", ".npz"):
            return p.read_bytes()
        if p.suffix == ".json":
            obj = json.loads(p.read_text(encoding="utf-8"))

            def strip_volatile(o):
                if isinstance(o, dict):
                    return {k: strip_volatile(v) for k, v in o.items()
                            if k not in ("elapsed_ms", "finished_at")}
                if isinstance(o, list):
                    return [strip_volatile(v) for v in o]
                return o

            return json.dumps(strip_volatile(obj), sort_keys=True, ensure_ascii=False,
                              separators=(",", ":")).encode("utf-8")
        if p.suffix == ".csv":
            rows = list(csv.reader(p.read_text(encoding="utf-8").splitlines()))
            if rows and "elapsed_ms" in rows[0]:
                col = rows[0].index("elapsed_ms")
                rows = [r[:col] + r[col + 1:] for r in rows]
            return json.dumps(rows, ensure_ascii=False).encode("utf-8")
        return p.read_bytes()

    hashes: dict[str, str] = {}
    for p in sorted(run_dir.rglob("*")):
        if p.is_file() and p.name != "run_manifest.json" and p.suffix != ".tmp":
            hashes[str(p.relative_to(run_dir))] = hashlib.sha256(
                canonical_bytes(p)).hexdigest()
    return hashes


def run_cli(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(ROOT / "run.py"), *args],
        cwd=str(ROOT), capture_output=True, text=True, timeout=300)


# ---------------------------------------------------------------------------
# 独立复算规则（与包内实现等价但独立书写，用于核对归因与推荐）
# ---------------------------------------------------------------------------

def independent_order(scores: np.ndarray) -> np.ndarray:
    return np.argsort(-scores, axis=1, kind="stable")


def independent_inversions(order_fp: np.ndarray, order_q: np.ndarray):
    m, n = order_fp.shape
    pos_q = np.empty((m, n), dtype=np.int64)
    rows = np.arange(m)[:, None]
    pos_q[rows, order_q] = np.arange(n)[None, :]
    result = {}
    for i in range(m):
        fp_seq = [int(j) for j in order_fp[i]]
        pairs = []
        for p in range(n):
            a = fp_seq[p]
            for q in range(p + 1, n):
                b = fp_seq[q]
                if int(pos_q[i, b]) < int(pos_q[i, a]):
                    pairs.append({"a": a, "b": b, "fp_rank_a": p, "fp_rank_b": q,
                                  "q_rank_a": int(pos_q[i, a]),
                                  "q_rank_b": int(pos_q[i, b])})
        pairs.sort(key=lambda x: (x["fp_rank_a"], x["fp_rank_b"]))
        if pairs:
            result[i] = pairs
    return result


def independent_pair_label(i, pair, Sfp, Sq, S_nosat, S_block, events, granularity, cfg):
    a, b = pair["a"], pair["b"]
    gap = float(cfg["close_score_gap"])
    m_fp = float(Sfp[i, a] - Sfp[i, b])
    m_q = float(Sq[i, a] - Sq[i, b])
    m_nosat = float(S_nosat[i, a] - S_nosat[i, b]) if S_nosat is not None else m_q
    m_block = float(S_block[i, a] - S_block[i, b]) if S_block is not None else m_q
    sat_touch = any(e["tensor"] == "X" and e["position"].get("artifact_index") == i
                    for e in events) or any(
        e["tensor"] == "W" and e["position"].get("type_index") in (a, b) for e in events)
    sat_effect = abs(m_q - m_nosat)
    merge_effect = abs(m_q - m_block)
    merged = granularity in ("merged_adjacent", "global")
    if sat_touch and m_q <= 1e-12 and m_nosat > 1e-12 and sat_effect > 1e-9:
        return "saturation"
    if merged and m_q <= 1e-12 and m_block > 1e-12 and merge_effect > 1e-9:
        return "merge_loss"
    if m_fp <= gap:
        return "close_scores"
    return "quant_rounding"


def verify_attribution_report(report: dict, Sfp, Sq, S_nosat, S_block, events,
                             cfg, order_fp=None, order_q=None) -> tuple[bool, str]:
    order_fp = independent_order(Sfp) if order_fp is None else order_fp
    order_q = independent_order(Sq) if order_q is None else order_q
    inv = independent_inversions(order_fp, order_q)
    ok = True
    detail = []
    for rec in report["records"]:
        i = rec["artifact_index"]
        pairs = inv.get(i, [])
        if not pairs:
            ok = False
            detail.append(f"artifact {i} 报告有归因但独立枚举无逆序对")
            continue
        expected_primary = independent_pair_label(
            i, pairs[0], Sfp, Sq, S_nosat, S_block, events,
            report["granularity"], cfg)
        if rec["primary_cause"] != expected_primary:
            ok = False
            detail.append(f"A{i + 1:03d} 主标签 {rec['primary_cause']} != 独立复算 {expected_primary}")
        reported_pairs = {(p["pair"]["a_type_id"], p["pair"]["b_type_id"]): p["label"]
                          for p in rec["inversion_pairs"]}
        for pair in pairs:
            key = (f"T{pair['a'] + 1:02d}", f"T{pair['b'] + 1:02d}")
            exp_label = independent_pair_label(
                i, pair, Sfp, Sq, S_nosat, S_block, events,
                report["granularity"], cfg)
            pair_key = (f"T{pair['a'] + 1:02d}", f"T{pair['b'] + 1:02d}")
            if reported_pairs.get(pair_key) != exp_label:
                ok = False
                detail.append(f"A{i + 1:03d} 逆序对 {key} 标签 "
                              f"{reported_pairs.get(key)} != {exp_label}")
        if rec.get("n_inversion_pairs") != len(rec["inversion_pairs"]):
            ok = False
    counts = report["artifact_label_counts"]
    recomputed_counts: dict[str, int] = {}
    for rec in report["records"]:
        recomputed_counts[rec["primary_cause"]] = recomputed_counts.get(rec["primary_cause"], 0) + 1
    if counts != recomputed_counts:
        ok = False
        detail.append(f"器物标签计数 {counts} != 记录重算 {recomputed_counts}")
    return ok, "; ".join(detail[:5])


def main() -> int:
    print("=" * 78)
    print("陶器形态量化匹配 — 独立验收")
    print("=" * 78)

    # A0. 环境 ---------------------------------------------------------------
    check("Python >= 3.10", sys.version_info >= (3, 10), sys.version.split()[0])
    try:
        import numpy as np_mod
        check("NumPy 可用", True, np_mod.__version__)
    except ImportError:
        check("NumPy 可用", False, "未安装 numpy")
        return _finish()

    # A1. 目录与配置 ----------------------------------------------------------
    for sub in ("config", "output"):
        check(f"目录存在 {sub}/", (ROOT / sub).is_dir())
    check("默认配置存在 config/quant_match.json", CONFIG_PATH.exists())
    raw_cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    for field in ("seed", "block_size_candidates", "scale_granularities",
                  "bit_width", "score_tolerance"):
        check(f"配置含必填字段 {field}", field in raw_cfg and raw_cfg[field] is not None)
    chk = run_cli("--config", str(CONFIG_PATH), "--check-config")
    check("run.py --check-config 退出码 0", chk.returncode == 0,
          chk.stderr.strip()[:200] or chk.stdout.strip().splitlines()[-1] if chk.stdout else "")
    cfg = load_config(CONFIG_PATH)

    # A2. 配置错误码（进程内严格校验） -----------------------------------------
    bad_cases = [
        ("missing_seed", {"block_size_candidates": [8], "scale_granularities": ["per_block"],
                          "bit_width": 8, "score_tolerance": 0.1},
         "E_CONFIG_MISSING_FIELD"),
        ("bad_bit_width", {"seed": 1, "block_size_candidates": [8],
                            "scale_granularities": ["per_block"], "bit_width": 7,
                            "score_tolerance": 0.1}, "E_CONFIG_INVALID_VALUE"),
        ("empty_candidates", {"seed": 1, "block_size_candidates": [],
                              "scale_granularities": ["per_block"], "bit_width": 8,
                              "score_tolerance": 0.1}, "E_CONFIG_INVALID_TYPE"),
        ("bad_granularity", {"seed": 1, "block_size_candidates": [8],
                              "scale_granularities": ["bogus"], "bit_width": 8,
                              "score_tolerance": 0.1}, "E_CONFIG_INVALID_VALUE"),
        ("zero_tolerance", {"seed": 1, "block_size_candidates": [8],
                            "scale_granularities": ["per_block"], "bit_width": 8,
                            "score_tolerance": 0}, "E_CONFIG_INVALID_VALUE"),
        ("primary_not_candidate",
         {"seed": 1, "block_size_candidates": [4, 8],
          "scale_granularities": ["per_block"], "bit_width": 8,
          "score_tolerance": 0.1, "primary": {"block_size": 99,
                                              "scale_granularity": "per_block"}},
         "E_CONFIG_INVALID_VALUE"),
    ]
    for name, bad, expected_code in bad_cases:
        try:
            validate_config(bad)
            check(f"非法配置拒绝[{name}]", False, "未抛 BusinessError")
        except BusinessError as exc:
            check(f"非法配置拒绝[{name}]", exc.code == expected_code,
                  f"code={exc.code} expected={expected_code}")

    # A3. CLI 拒绝路径 + 已有运行记录保留 --------------------------------------
    before_runs = sorted(p.name for p in OUTPUT_ROOT.glob("*") if p.is_dir()) \
        if OUTPUT_ROOT.exists() else []
    preserved_hash = None
    main_scores = RUN_DIR / "scores" / "scores_quant_primary.npy"
    if main_scores.exists():
        preserved_hash = sha256_file(main_scores)

    with tempfile.TemporaryDirectory(prefix="quant_cfg_bad_") as tmp:
        tmp_path = Path(tmp)
        bad_json = tmp_path / "bad.json"
        bad_json.write_text('{"seed": 1,', encoding="utf-8")  # 语法错误
        p = run_cli("--config", str(bad_json))
        check("CLI 坏 JSON 退出码 2", p.returncode == 2, f"rc={p.returncode}")
        check("CLI 坏 JSON 返回 E_CONFIG_PARSE", "E_CONFIG_PARSE" in p.stderr,
              p.stderr.strip()[:160])
        missing = tmp_path / "nope.json"
        p2 = run_cli("--config", str(missing))
        check("CLI 缺文件退出码 2 且 E_CONFIG_NOT_FOUND",
              p2.returncode == 2 and "E_CONFIG_NOT_FOUND" in p2.stderr,
              p2.stderr.strip()[:160])
        miss_field = tmp_path / "miss.json"
        miss_field.write_text(json.dumps(
            {"seed": 1, "block_size_candidates": [8],
             "scale_granularities": ["per_block"], "bit_width": 8}), encoding="utf-8")
        p3 = run_cli("--config", str(miss_field))
        check("CLI 缺字段退出码 2 且 E_CONFIG_MISSING_FIELD",
              p3.returncode == 2 and "E_CONFIG_MISSING_FIELD" in p3.stderr,
              p3.stderr.strip()[:160])

    rej_log = ROOT / "output" / "config_rejections.jsonl"
    check("拒绝记录追加 output/config_rejections.jsonl", rej_log.exists())
    if rej_log.exists():
        last = [json.loads(line) for line in rej_log.read_text(encoding="utf-8").splitlines()
                if line.strip()][-1]
        check("拒绝记录含错误码", str(last.get("error_code", "")).startswith("E_CONFIG"),
              last.get("error_code", ""))

    after_runs = sorted(p.name for p in OUTPUT_ROOT.glob("*") if p.is_dir()) \
        if OUTPUT_ROOT.exists() else []
    check("拒绝配置后已有运行目录全部保留", all(r in after_runs for r in before_runs),
          f"before={len(before_runs)} after={len(after_runs)}")
    if preserved_hash is not None:
        check("拒绝配置未改动已有主运行得分文件",
              sha256_file(main_scores) == preserved_hash)

    # A4. 运行验收主 run 两次，验证同配置跨进程可复现 ---------------------------
    skip_run = "--skip-run" in sys.argv
    if not skip_run:
        r1 = run_cli("--config", str(CONFIG_PATH), "--run-id", RUN_ID)
        check("验收运行首次 CLI 成功", r1.returncode == 0, r1.stderr.strip()[-400:])
        hash1 = hash_run_artifacts(RUN_DIR)
        r2 = run_cli("--config", str(CONFIG_PATH), "--run-id", RUN_ID)
        check("验收运行第二次 CLI 成功（同配置重跑）", r2.returncode == 0,
              r2.stderr.strip()[-400:])
        hash2 = hash_run_artifacts(RUN_DIR)
        diffs = [k for k in hash1 if hash1.get(k) != hash2.get(k)]
        check("同配置跨进程重跑所有产物逐字节一致（manifest 时间戳除外）",
              not diffs, f"差异文件={diffs[:5]}")

    if not RUN_DIR.exists():
        check(f"验收运行目录存在 {RUN_ID}", False)
        return _finish()
    check(f"验收运行目录存在 {RUN_ID}", True, str(RUN_DIR))
    manifest = load_json(RUN_DIR / "run_manifest.json")
    check("run_manifest 状态 completed", manifest.get("status") == "completed")

    # B. 种子合成可复现 + FP32 独立参考 ---------------------------------------
    data_saved_X = np.load(RUN_DIR / "data" / "feature_matrix.npy")
    data_saved_W = np.load(RUN_DIR / "data" / "weight_matrix.npy")
    gen1 = generate_matrices(cfg)
    gen2 = generate_matrices(cfg)
    check("固定种子同进程两次合成完全一致",
          np.array_equal(gen1.X, gen2.X) and np.array_equal(gen1.W, gen2.W))
    check("保存矩阵与固定种子合成一致",
          np.array_equal(gen1.X, data_saved_X) and np.array_equal(gen1.W, data_saved_W))

    Sfp_saved = np.load(RUN_DIR / "scores" / "scores_fp32.npy")
    Sfp_ind = np.matmul(data_saved_X.astype(np.float32),
                         data_saved_W.astype(np.float32)).astype(np.float64)
    fp_diff = np.abs(Sfp_saved - Sfp_ind)
    check("FP32 参考路径与验收独立 float32 matmul 逐元素一致",
          bool(np.allclose(Sfp_saved, Sfp_ind, atol=1e-5, rtol=1e-5)),
          f"max_abs_diff={fp_diff.max():.3e}")

    # C. 独立重写逐块对称量化 + int64 分块乘复算主路径 --------------------------
    blocks = load_json(RUN_DIR / "data" / "feature_blocks.json")
    bw = int(cfg["bit_width"])
    qmax = 2 ** (bw - 1) - 1
    primary_gran = cfg["primary"]["scale_granularity"]
    check("主路径粒度为 per_block（与独立复算口径一致）", primary_gran == "per_block",
          primary_gran)
    Sq_ind = np.zeros_like(Sfp_saved)
    for blk in blocks:
        cols = list(blk["cols"])
        sx = float(np.max(np.abs(data_saved_X[:, cols])) / qmax)
        sw = float(np.max(np.abs(data_saved_W[cols, :])) / qmax)
        qx = np.clip(np.round(data_saved_X[:, cols] / sx), -qmax, qmax).astype(np.int64)
        qw = np.clip(np.round(data_saved_W[cols, :] / sw), -qmax, qmax).astype(np.int64)
        Sq_ind += (qx @ qw).astype(np.float64) * sx * sw
    Sq_saved = np.load(RUN_DIR / "scores" / "scores_quant_primary.npy")
    q_diff = np.abs(Sq_saved - Sq_ind)
    check("独立量化整数乘复算与主路径得分逐元素一致",
          bool(np.allclose(Sq_saved, Sq_ind, atol=1e-8, rtol=1e-8)),
          f"max_abs_diff={q_diff.max():.3e}")

    # 排序文件与得分一致
    fp_rank_lines = (RUN_DIR / "scores" / "rankings_fp32.csv").read_text(encoding="utf-8").splitlines()
    q_rank_lines = (RUN_DIR / "scores" / "rankings_quant_primary.csv").read_text(encoding="utf-8").splitlines()
    fp_order_ind = independent_order(Sfp_saved)
    q_order_ind = independent_order(Sq_saved)
    fp_csv_ok = all(
        "|".join(f"T{int(j) + 1:02d}" for j in fp_order_ind[i]) in fp_rank_lines[i + 1]
        for i in range(Sfp_saved.shape[0]))
    q_csv_ok = all(
        "|".join(f"T{int(j) + 1:02d}" for j in q_order_ind[i]) in q_rank_lines[i + 1]
        for i in range(Sq_saved.shape[0]))
    check("FP 排序 CSV 与 FP 得分排序一致", fp_csv_ok)
    check("量化排序 CSV 与量化得分排序一致", q_csv_ok)

    # D. 误差报告与超容差清单 --------------------------------------------------
    err = load_json(RUN_DIR / "analysis" / "error_report_primary.json")
    absdiff = np.abs(Sq_saved - Sfp_saved)
    check("误差报告 global_max_abs_err 一致",
          abs(err["global_max_abs_err"] - float(absdiff.max())) < 1e-12,
          f"report={err['global_max_abs_err']:.6f} recompute={absdiff.max():.6f}")
    tol = float(cfg["score_tolerance"])
    over_ind = np.argwhere(absdiff > tol)
    check("超容差元素数量一致", err["n_over_tol_elements"] == len(over_ind),
          f"report={err['n_over_tol_elements']} recompute={len(over_ind)}")
    over_csv = list(csv.DictReader((RUN_DIR / "analysis" / "over_tolerance_elements.csv").open(encoding="utf-8")))
    check("超容差清单 CSV 行数一致", len(over_csv) == len(over_ind))
    csv_err_ok = all(abs(float(r["abs_error"]) - float(absdiff[int(r["artifact_index"]),
                                                              int(r["type_index"])])) < 1e-9
                     for r in over_csv)
    check("超容差清单逐元素误差值一致", csv_err_ok)
    per_art_ok = all(
        abs(pa["max_abs_err"] - float(absdiff[pa["artifact_index"]].max())) < 1e-12
        for pa in err["per_artifact"])
    check("逐器物最大误差汇总一致", per_art_ok)

    # D2. 主路径饱和记录与原始码越界重算 ---------------------------------------
    codes = np.load(RUN_DIR / "saturation" / "codes_primary.npz")
    ev_primary = load_json(RUN_DIR / "saturation" / "saturation_events_primary.json")
    for side, raw_key, clamp_key in (("X", "qx_raw", "qx_clamped"),
                                      ("W", "qw_raw", "qw_clamped")):
        raw = codes[raw_key]
        clamped = codes[clamp_key]
        viol = int(np.sum((raw > qmax) | (raw < -qmax)))
        check(f"主路径 {side} 码截断一致性（clamp==clip(raw)）",
              np.array_equal(clamped, np.clip(raw, -qmax, qmax)))
        side_events = [e for e in ev_primary if e["tensor"] == side]
        check(f"主路径 {side} 饱和事件数与越界码数一致", len(side_events) == viol,
              f"events={len(side_events)} violations={viol}")
    check("主路径（极值标定）饱和事件为 0，与结构预期一致", len(ev_primary) == 0)

    # E. 缩放参数表与独立极值复算 ----------------------------------------------
    audit = load_json(RUN_DIR / "scales" / "scale_audit.json")
    check("scale_audit 全部核对匹配", bool(audit["all_match"]),
          f"checks={audit['n_checks']} mismatch={audit['mismatch_count']}")
    gran_groups = {
        "per_channel": [[k] for b in blocks for k in b["cols"]],
        "per_block": [list(b["cols"]) for b in blocks],
        "merged_adjacent": [sum((list(blocks[i]["cols"]) for i in
                                 range(0, len(blocks), 2) if i < len(blocks)), [])
                            for _ in [0]] and [
            [k for bi in pair if bi < len(blocks) for k in blocks[bi]["cols"]]
            for pair in [(i, i + 1) for i in range(0, len(blocks), 2)]],
        "global": [list(range(data_saved_X.shape[1]))],
    }
    scale_table_ok = True
    scale_detail = ""
    for gran, groups_cols in gran_groups.items():
        table = load_json(RUN_DIR / "scales" / f"scale_table_{gran}.json")
        for p in table:
            cols = p["channels"]
            if p["tensor"] == "X":
                exp_s = float(np.max(np.abs(data_saved_X[:, cols])) / qmax)
            else:
                exp_s = float(np.max(np.abs(data_saved_W[cols, :])) / qmax)
            if abs(p["scale"] - exp_s) > 1e-12 * max(1.0, exp_s):
                scale_table_ok = False
                scale_detail = f"{gran}/{p['tensor']}/{p['group_id']} scale mismatch"
            if p["zero_point"] != 0:
                scale_table_ok = False
    check("全部粒度缩放表 scale/zp 与独立极值复算一致", scale_table_ok, scale_detail)
    # 合并表必须确实是相邻块池化极值（merged_adjacent 两组的 channels 覆盖）
    merged_table = load_json(RUN_DIR / "scales" / "scale_table_merged_adjacent.json")
    merge_ids = sorted(p["group_id"] for p in merged_table if p["tensor"] == "X")
    check("合并缩放表输出相邻块合并组", merge_ids == ["merge0", "merge1"], str(merge_ids))
    ranges_csv = (RUN_DIR / "scales" / "representable_ranges.csv").read_text(encoding="utf-8")
    check("可表示区间/饱和边界表已输出", "representable_lo" in ranges_csv
          and "sat_bound_hi" in ranges_csv)

    # F. 主归因报告独立复算 -----------------------------------------------------
    attr_report = load_json(RUN_DIR / "analysis" / "displacement_attribution.json")
    cf = np.load(RUN_DIR / "analysis" / "counterfactual_scores.npz")
    ok_req, detail_req = verify_attribution_report(
        attr_report["required_attribution"], Sfp_saved, Sq_saved,
        cf["scores_nosat"], cf["scores_per_block"], ev_primary, cfg,
        order_fp=fp_order_ind, order_q=q_order_ind)
    check("主口径(超容差错位)归因标签独立复算一致", ok_req, detail_req)
    ok_all, detail_all = verify_attribution_report(
        attr_report["all_displaced_attribution"], Sfp_saved, Sq_saved,
        cf["scores_nosat"], cf["scores_per_block"], ev_primary, cfg,
        order_fp=fp_order_ind, order_q=q_order_ind)
    check("全量错位归因标签独立复算一致", ok_all, detail_all)
    close_cases = attr_report["all_displaced_attribution"]["artifact_label_counts"].get(
        "close_scores", 0)
    check("主路径存在 close_scores 真实案例", close_cases >= 1, f"count={close_cases}")

    # G. 扫描对比表 / 块大小不变性 / 推荐复算 ----------------------------------
    table_path = RUN_DIR / "sweep" / "comparison_table.csv"
    table_rows = list(csv.DictReader(table_path.open(encoding="utf-8")))
    check("扫描组合数 = 块大小候选 x 粒度候选 = 16", len(table_rows)
          == len(cfg["block_size_candidates"]) * len(cfg["scale_granularities"]),
          f"rows={len(table_rows)}")
    fp_for_combo = Sfp_saved
    metric_recompute_ok = True
    invariance_ok = True
    for r in table_rows:
        cid = r["combo_id"]
        cs = np.load(RUN_DIR / "combos" / cid / "scores_quant.npy")
        corder = np.load(RUN_DIR / "combos" / cid / "order.npy")
        recomputed_max = float(np.abs(cs - fp_for_combo).max())
        if abs(recomputed_max - float(r["max_abs_err"])) > 1e-6:
            metric_recompute_ok = False
        if not np.array_equal(corder, independent_order(cs)):
            metric_recompute_ok = False
    check("对比表误差指标可由各 combo 得分复算、order 与得分一致", metric_recompute_ok)
    for gran in cfg["scale_granularities"]:
        gran_rows = [r for r in table_rows if r["granularity"] == gran]
        base = np.load(RUN_DIR / "combos" / gran_rows[0]["combo_id"]
                       / "scores_quant.npy")
        for r in gran_rows[1:]:
            other = np.load(RUN_DIR / "combos" / r["combo_id"] / "scores_quant.npy")
            if not np.array_equal(base, other):
                invariance_ok = False
    check("同粒度不同 block_size 整数路径得分逐元素相同（累加精确性）", invariance_ok)

    # 推荐代价独立复算
    w = cfg["recommendation_weights"]
    dims = ["max_abs_err", "rank_position_mae", "logical_bytes_total", "n_scale_pairs"]
    weight_map = {"max_abs_err": w["accuracy"], "rank_position_mae": w["ranking"],
                  "logical_bytes_total": w["memory"], "n_scale_pairs": w["scale_overhead"]}
    normed = {}
    for d in dims:
        vals = [float(r[d]) for r in table_rows]
        lo, hi = min(vals), max(vals)
        normed[d] = [0.0 if hi - lo <= 1e-15 else (v - lo) / (hi - lo) for v in vals]
    recomputed_cost = []
    for idx, r in enumerate(table_rows):
        cost = sum(weight_map[d] * normed[d][idx] for d in dims)
        recomputed_cost.append(cost)
        if abs(cost - float(r["recommend_cost"])) > 1e-9:
            check("CSV recommend_cost 与权重复算一致", False,
                  f"{r['combo_id']} {cost:.9f} vs {r['recommend_cost']}")
            break
    else:
        check("CSV recommend_cost 与权重复算一致", True)
    winner_idx = min(range(len(table_rows)),
                     key=lambda idx: (recomputed_cost[idx], idx))
    rec = load_json(RUN_DIR / "sweep" / "recommendation.json")
    check("推荐 winner 可由对比表+权重独立复算",
          rec["winner_id"] == table_rows[winner_idx]["combo_id"],
          f"report={rec['winner_id']} recompute={table_rows[winner_idx]['combo_id']}")
    # 短名单 = 每粒度代价最低（同代价按 CSV 顺序），再按代价排序
    best_idx_per_gran: dict[str, int] = {}
    for idx, r in enumerate(table_rows):
        g = r["granularity"]
        if g not in best_idx_per_gran or \
                (recomputed_cost[idx], idx) < (
                    recomputed_cost[best_idx_per_gran[g]], best_idx_per_gran[g]):
            best_idx_per_gran[g] = idx
    shortlist_idx = sorted(best_idx_per_gran.values(),
                            key=lambda idx: (recomputed_cost[idx], idx))
    expected_short_ids = [table_rows[idx]["combo_id"] for idx in shortlist_idx]
    reported_short_ids = [s["combo_id"] for s in rec["ranked_recommendations"]]
    check("推荐短名单为各粒度最优且按代价排序", reported_short_ids == expected_short_ids,
          f"reported={reported_short_ids} expected={expected_short_ids}")
    check("每条推荐均有依据文本", all(len(s.get("basis", "")) > 20
                                      for s in rec["ranked_recommendations"]))

    # 组合归因总览：merge_loss 真实出现于合并粒度
    overview = load_json(RUN_DIR / "analysis" / "combo_attribution_overview.json")
    merge_seen = any(v["artifact_label_counts"].get("merge_loss", 0) > 0
                     for k, v in overview.items()
                     if k.startswith(("merged_adjacent", "global")))
    check("扫描合并粒度存在 merge_loss 真实归因", merge_seen)
    sweep_no_sat_label = all(
        "saturation" not in v["artifact_label_counts"] for v in overview.values())
    check("极值标定扫描组合无 saturation 归因（与 0 饱和事件一致）", sweep_no_sat_label)
    for cid, v in overview.items():
        attr_c = load_json(RUN_DIR / "combos" / cid / "attribution.json")
        ok_counts = sum(attr_c["artifact_label_counts"].values()) == attr_c["n_attributed"]
        if not ok_counts:
            check(f"组合归因计数自洽[{cid}]", False)
            break
    else:
        check("全部 16 个 combo 归因计数自洽", True)

    # H. 饱和压力诊断独立复算 ---------------------------------------------------
    sdir = RUN_DIR / "diagnostics" / "saturation_stress"
    s_events = load_json(sdir / "saturation_events_stress.json")
    s_codes = np.load(sdir / "codes_stress.npz")
    s_scores = np.load(sdir / "scores_quant_stress.npy")
    s_nosat = np.load(sdir / "scores_nosat_stress.npy")
    for raw_key, clamp_key, tensor in (("qx_raw", "qx_clamped", "X"),
                                       ("qw_raw", "qw_clamped", "W")):
        raw, clamped = s_codes[raw_key], s_codes[clamp_key]
        viol = int(np.sum((raw > qmax) | (raw < -qmax)))
        ev_n = len([e for e in s_events if e["tensor"] == tensor])
        check(f"压力诊断 {tensor} 饱和事件数与越界码一致", ev_n == viol,
              f"events={ev_n} violations={viol}")
        check(f"压力诊断 {tensor} clamp 一致性",
              np.array_equal(clamped, np.clip(raw, -qmax, qmax)))
    s_attr = load_json(sdir / "displacement_attribution_stress.json")
    ok_s, detail_s = verify_attribution_report(
        s_attr, Sfp_saved, s_scores, s_nosat, s_scores, s_events, cfg,
        order_fp=fp_order_ind, order_q=independent_order(s_scores))
    check("压力诊断归因标签独立复算一致", ok_s, detail_s)
    sat_artifacts = s_attr["artifact_label_counts"].get("saturation", 0)
    check("压力诊断存在 saturation 归因案例", sat_artifacts >= 1, f"count={sat_artifacts}")
    sat_restore_ok = all(
        rec["attribution"]["evidence"]["nosat_restores_fp_order"]
        for rec in s_attr["records"] if rec["primary_cause"] == "saturation")
    check("所有 saturation 主标签均满足去截断反事实恢复 FP 次序", sat_restore_ok)
    max_trunc = max(e["truncation_real"] for e in s_events)
    check("饱和截断量为正且有量级记录", max_trunc > 1.0, f"max_trunc_real={max_trunc:.3f}")

    # I. 三类归因覆盖总验收 ----------------------------------------------------
    all_labels = set(attr_report["all_displaced_attribution"]["artifact_label_counts"])
    all_labels.update(
        lbl for v in overview.values() for lbl in v["artifact_label_counts"])
    all_labels.update(s_attr["artifact_label_counts"])
    check("三类归因标签在整包产物中均成立",
          {"close_scores", "merge_loss", "saturation"} <= all_labels,
          f"labels={sorted(all_labels)}")

    return _finish()


def _finish() -> int:
    passed = sum(1 for _, ok, _ in CHECKS if ok)
    total = len(CHECKS)
    print("=" * 78)
    print(f"验收结果：{passed}/{total} 项通过")
    failed = [name for name, ok, _ in CHECKS if not ok]
    if failed:
        print("失败项：")
        for name in failed:
            print(f"  - {name}")
        return 1
    print("全部验收项通过：FP32 逐元素误差、排序错位归因、饱和记录、配置推荐一致成立。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
