"""按题目验收口径独立计算全部指标（只读取台账、标注片段、音频与性能侧车）。"""
from __future__ import annotations

import csv
import json
import statistics
from pathlib import Path

import numpy as np

from . import audio, dtw, paths, phonology, store
from .store import LEDGER_HEADER, REVIEW_HEADER, ANCHOR_HEADER

MI6 = 6 * 1024 * 1024

BOUNDARY_RATIO_MIN = 0.80
BOUNDARY_MEDIAN_MAX_MS = 60.0
KEYWORD_RATIO_MIN = 0.85
KEYWORD_TOL_MS = 150.0
BOUNDARY_TOL_MS = 100.0
COV_A, LC_A = 0.92, 0.12
COV_B, LC_B = 0.95, 0.20
LIST_RATIO_MAX = 0.20
MISS_RATE_MAX = 0.05
CONSISTENCY_MIN = 0.90
TIME_RATIO_STRICT, RSS_STRICT_MIB = 0.5, 500.0
TIME_RATIO_RELAX, RSS_RELAX_MIB = 0.7, 700.0
CONSIST_COST_MAX = 0.05


def load_all_labels() -> list[dict]:
    labels = []
    for frag_path in sorted(paths.ANNOTATION_DIR.glob("frag_*.json")):
        data = json.loads(frag_path.read_text(encoding="utf-8"))
        for lab in data.get("labels", []):
            labels.append({
                "fragment_id": data["fragment_id"],
                "source_file": data["source_file"],
                "source_stem": data["source_stem"],
                **lab,
            })
    return labels


def _read_csv_dict(path: Path, header: list[str] | None = None) -> list[dict]:
    if not path.exists():
        return []
    with open(path, "r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        if header is not None and reader.fieldnames != header:
            return [{"__header_mismatch__": True, "actual": reader.fieldnames}]
        return list(reader)


def content_consistency(labels: list[dict], ledger_by_key: dict) -> dict:
    """按各字词自身对齐时长回溯音频，与人工标注界定的内容做模板 DTW 判定。"""
    cache: dict[str, tuple[np.ndarray, np.ndarray]] = {}

    def file_features(stem: str):
        if stem not in cache:
            wav_path = paths.AUDIO_DIR / f"{stem}.wav"
            x, sr = audio.load_wav(wav_path)
            x_hp = audio.highpass(x, sr, cutoff=80.0, order=2)
            cache[stem] = (x_hp, sr)
        return cache[stem]

    results = []
    oracle_costs = []
    for lab in labels:
        key = (lab["source_file"], int(lab["token_index"]))
        row = ledger_by_key.get(key)
        if row is None:
            results.append({"key": key, "consistent": False, "cost": None,
                            "reason": "missing_ledger_row"})
            continue
        x_hp, sr = file_features(lab["source_stem"])
        s = float(row["开始时刻s"])
        e = float(row["结束时刻s"])
        a0, a1 = int(s * sr), max(int(e * sr), int(s * sr) + audio.WIN)
        window = x_hp[a0:a1]
        if len(window) < audio.WIN:
            window = np.pad(window, (0, audio.WIN - len(window)))
        wfeat = audio.mel_features(window)
        wz = audio.shape_normalize(wfeat)
        try:
            tfeat, _ = phonology.canonical_template(lab["reading_pinyin"])
            tz = audio.shape_normalize(tfeat)
            cost = dtw.full_dtw_cost(tz, wz)
        except Exception as exc:  # 模板异常不应中断验收
            cost = 99.0
        #  oracle 区间诊断（证明检查器本身在真值边界上成立）
        oa0, oa1 = int(lab["start_s"] * sr), max(int(lab["end_s"] * sr),
                                                int(lab["start_s"] * sr) + audio.WIN)
        owin = x_hp[oa0:oa1]
        if len(owin) < audio.WIN:
            owin = np.pad(owin, (0, audio.WIN - len(owin)))
        ofeat = audio.mel_features(owin)
        oz = audio.shape_normalize(ofeat)
        try:
            oracle_costs.append(dtw.full_dtw_cost(tz, oz))
        except Exception:
            pass
        consistent = cost <= CONSIST_COST_MAX
        conds = lab.get("conditions", [])
        results.append({
            "key": list(key), "fragment": lab["fragment_id"],
            "group": lab.get("keyword_group", ""),
            "conditions": conds, "cost": round(float(cost), 4),
            "consistent": bool(consistent),
        })

    n = len(results)
    passed = sum(1 for r in results if r.get("consistent"))
    by_condition: dict[str, dict] = {}
    for tag in ("word_head_masked", "near_long_pause"):
        sub = [r for r in results if tag in r.get("conditions", [])]
        if sub:
            p = sum(1 for r in sub if r.get("consistent"))
            by_condition[tag] = {"n": len(sub), "consistent": p,
                                  "ratio": round(p / len(sub), 4)}
    costs = [r["cost"] for r in results if r.get("cost") is not None]
    return {
        "n": n,
        "passed": passed,
        "ratio": round(passed / max(n, 1), 4),
        "threshold_cost": CONSIST_COST_MAX,
        "mean_cost": round(float(np.mean(costs)), 4) if costs else None,
        "median_cost": round(float(np.median(costs)), 4) if costs else None,
        "oracle_mean_cost": round(float(np.mean(oracle_costs)), 4) if oracle_costs else None,
        "by_condition": by_condition,
        "worst_examples": sorted(results, key=lambda r: -(r.get("cost") or 0))[:10],
    }


def run_evaluation() -> dict:
    paths.ensure_dirs()
    manifest = json.loads(paths.MANIFEST_PATH.read_text(encoding="utf-8"))
    ledger = _read_csv_dict(paths.LEDGER_PATH, LEDGER_HEADER)
    header_ok = not ledger or "__header_mismatch__" not in ledger[0]
    if ledger and "__header_mismatch__" in ledger[0]:
        header_ok = False
    ledger_by_key = {(r["录音文件"], int(r["字词序号"])): r for r in ledger
                      if "录音文件" in r}
    review = _read_csv_dict(paths.REVIEW_LIST_PATH, REVIEW_HEADER)
    anchors = _read_csv_dict(paths.ANCHORS_PATH, ANCHOR_HEADER)
    labels = load_all_labels()

    # ---- 要求 1：普通字词边界口径 ----
    word_max_err: list[float] = []
    pooled_err: list[float] = []
    boundary_detail = []
    for lab in labels:
        row = ledger_by_key.get((lab["source_file"], int(lab["token_index"])))
        if row is None:
            continue
        ds = (float(row["开始时刻s"]) - float(lab["start_s"])) * 1000.0
        de = (float(row["结束时刻s"]) - float(lab["end_s"])) * 1000.0
        word_max_err.append(max(abs(ds), abs(de)))
        pooled_err.extend([abs(ds), abs(de)])
        boundary_detail.append({"key": [lab["source_file"], lab["token_index"]],
                                "group": lab.get("keyword_group", ""),
                                "ds_ms": round(ds, 1), "de_ms": round(de, 1)})
    n_boundary = len(word_max_err)
    boundary_ratio_100 = sum(e <= BOUNDARY_TOL_MS for e in word_max_err) / max(n_boundary, 1)
    median_word_max = statistics.median(word_max_err) if word_max_err else None
    median_pooled = statistics.median(pooled_err) if pooled_err else None

    # ---- 要求 2：关键词时刻口径 ----
    kw_labels = [l for l in labels if l.get("keyword_group")]
    kw_dev: list[float] = []
    kw_start_err: list[float] = []
    bad_keywords: list[dict] = []
    for lab in kw_labels:
        row = ledger_by_key.get((lab["source_file"], int(lab["token_index"])))
        if row is None:
            kw_dev.append(9999.0)
            bad_keywords.append({"key": [lab["source_file"], lab["token_index"]],
                                 "group": lab["keyword_group"], "dev_ms": 9999.0,
                                 "surface": lab["surface"]})
            continue
        ds = (float(row["开始时刻s"]) - float(lab["start_s"])) * 1000.0
        de = (float(row["结束时刻s"]) - float(lab["end_s"])) * 1000.0
        dev = max(abs(ds), abs(de))
        kw_dev.append(dev)
        kw_start_err.append(abs(ds))
        if dev > KEYWORD_TOL_MS:
            bad_keywords.append({"key": [lab["source_file"], int(lab["token_index"])],
                                 "group": lab["keyword_group"],
                                 "surface": lab["surface"],
                                 "spoken": lab.get("spoken"),
                                 "dev_ms": round(dev, 1),
                                 "ds_ms": round(ds, 1), "de_ms": round(de, 1)})
    n_kw = len(kw_dev)
    kw_ratio_150 = sum(e <= KEYWORD_TOL_MS for e in kw_dev) / max(n_kw, 1)
    kw_start_ratio_150 = sum(e <= KEYWORD_TOL_MS for e in kw_start_err) / max(n_kw, 1)

    # ---- 要求 3：覆盖率 / 低置信组合 ----
    n_total = len(ledger)
    n_failed = sum(1 for r in ledger if r.get("对齐状态") == "failed")
    n_located = n_total - n_failed
    n_low = sum(1 for r in ledger if r.get("低置信") == "是")
    coverage = n_located / max(n_total, 1)
    low_ratio = n_low / max(n_total, 1)
    combo_a = coverage >= COV_A and low_ratio <= LC_A
    combo_b = coverage >= COV_B and low_ratio <= LC_B

    # ---- 要求 5：清单一致性与漏列 ----
    review_keys = {(r["录音文件"], int(r["字词序号"])) for r in review
                   if "录音文件" in r}
    flagged_keys = {(r["录音文件"], int(r["字词序号"])) for r in ledger
                    if r.get("低置信") == "是"}
    list_matches_ledger = review_keys == flagged_keys
    list_ratio = len(review_keys) / max(n_total, 1)
    missed_bad = [b for b in bad_keywords
                   if (b["key"][0], int(b["key"][1])) not in review_keys]
    miss_rate = len(missed_bad) / max(len(bad_keywords), 1) if bad_keywords else 0.0

    # ---- 关键词锚点隔离 ----
    anchor_keys = {(r["录音文件"], int(r["字词序号"])) for r in anchors
                   if "录音文件" in r}
    anchor_guard = anchor_keys.isdisjoint(flagged_keys) and all(
        ledger_by_key[k].get("关键词组") for k in anchor_keys if k in ledger_by_key)
    kw_low_keys = {(r["录音文件"], int(r["字词序号"])) for r in ledger
                   if r.get("关键词组") and r.get("低置信") == "是"}
    anchor_guard = anchor_guard and anchor_keys.isdisjoint(kw_low_keys)

    # ---- 要求 6：内容一致性 ----
    consistency = content_consistency(labels, ledger_by_key)

    # ---- 要求 7：时延与内存（worker 侧车） ----
    perf_items = []
    for perf_path in sorted(paths.PERF_DIR.glob("*.json")):
        perf = json.loads(perf_path.read_text(encoding="utf-8"))
        perf_items.append(perf)
    max_ratio = max((p["ratio"] for p in perf_items), default=None)
    max_rss = max((p["peak_rss_mib"] for p in perf_items), default=None)
    perf_strict = (max_ratio is not None and max_ratio <= TIME_RATIO_STRICT
                   and max_rss is not None and max_rss <= RSS_STRICT_MIB)
    perf_relax = (max_ratio is not None and max_ratio <= TIME_RATIO_RELAX
                  and max_rss is not None and max_rss <= RSS_RELAX_MIB)

    # ---- 要求 8：记录体积与往返 ----
    records_size = paths.LEDGER_PATH.stat().st_size + paths.RECORDS_PATH.stat().st_size
    review_size = paths.REVIEW_LIST_PATH.stat().st_size if paths.REVIEW_LIST_PATH.exists() else 0
    anchors_size = paths.ANCHORS_PATH.stat().st_size if paths.ANCHORS_PATH.exists() else 0
    roundtrip = json.loads(paths.ROUNDTRIP_PATH.read_text(encoding="utf-8")) \
        if paths.ROUNDTRIP_PATH.exists() else {"ok": False}
    tokenization = json.loads(paths.TOKENIZATION_PATH.read_text(encoding="utf-8")) \
        if paths.TOKENIZATION_PATH.exists() else {"all_complete": False}
    tokenization_ok = bool(tokenization.get("all_complete")) and \
        tokenization.get("total_tokens") == manifest.get("total_tokens")

    criteria = {
        "word_boundary_ratio_ge_0.80": {
            "value": round(boundary_ratio_100, 4), "threshold": BOUNDARY_RATIO_MIN,
            "pass": boundary_ratio_100 >= BOUNDARY_RATIO_MIN, "n": n_boundary},
        "word_boundary_median_max_ms_le_60": {
            "value": round(median_word_max, 2) if median_word_max is not None else None,
            "threshold": BOUNDARY_MEDIAN_MAX_MS,
            "pass": (median_word_max is not None and median_word_max <= BOUNDARY_MEDIAN_MAX_MS)},
        "keyword_moment_ratio_ge_0.85": {
            "value": round(kw_ratio_150, 4), "threshold": KEYWORD_RATIO_MIN,
            "pass": kw_ratio_150 >= KEYWORD_RATIO_MIN, "n": n_kw,
            "start_only_ratio": round(kw_start_ratio_150, 4)},
        "coverage_lowconf_combo_A": {
            "coverage": round(coverage, 4), "low_conf_ratio": round(low_ratio, 4),
            "coverage_min": COV_A, "low_conf_max": LC_A, "pass": combo_a},
        "coverage_lowconf_combo_B": {
            "coverage": round(coverage, 4), "low_conf_ratio": round(low_ratio, 4),
            "coverage_min": COV_B, "low_conf_max": LC_B, "pass": combo_b},
        "review_list_ratio_le_0.20": {
            "value": round(list_ratio, 4), "threshold": LIST_RATIO_MAX,
            "pass": list_ratio <= LIST_RATIO_MAX, "n_listed": len(review_keys)},
        "review_list_matches_ledger": {"pass": list_matches_ledger},
        "keyword_miss_rate_le_0.05": {
            "value": round(miss_rate, 4), "threshold": MISS_RATE_MAX,
            "pass": miss_rate <= MISS_RATE_MAX,
            "bad_keywords": len(bad_keywords), "missed": len(missed_bad)},
        "keyword_anchor_guard": {"pass": anchor_guard, "n_anchors": len(anchor_keys)},
        "content_consistency_ge_0.90": {
            "value": consistency["ratio"], "threshold": CONSISTENCY_MIN,
            "pass": consistency["ratio"] >= CONSISTENCY_MIN, "n": consistency["n"]},
        "perf_strict_0.5x_500MiB": {
            "max_time_ratio": max_ratio, "max_rss_mib": max_rss,
            "pass": perf_strict, "items": perf_items},
        "perf_relaxed_0.7x_700MiB": {
            "max_time_ratio": max_ratio, "max_rss_mib": max_rss, "pass": perf_relax},
        "records_size_le_6MiB": {
            "bytes": records_size, "mib": round(records_size / 1024 / 1024, 3),
            "threshold_mib": 6, "pass": records_size <= MI6},
        "roundtrip_identical": {"pass": bool(roundtrip.get("ok")),
                                "errors": roundtrip.get("errors", [])},
        "token_sequence_integrity": {"pass": tokenization_ok,
                                     "total_tokens": tokenization.get("total_tokens"),
                                     "manifest_tokens": manifest.get("total_tokens")},
        "ledger_fixed_header": {"pass": header_ok, "header": LEDGER_HEADER},
    }
    required_pass = [
        "word_boundary_ratio_ge_0.80",
        "word_boundary_median_max_ms_le_60",
        "keyword_moment_ratio_ge_0.85",
        "coverage_lowconf_combo_A",
        "review_list_ratio_le_0.20",
        "review_list_matches_ledger",
        "keyword_miss_rate_le_0.05",
        "keyword_anchor_guard",
        "content_consistency_ge_0.90",
        "perf_strict_0.5x_500MiB",
        "records_size_le_6MiB",
        "roundtrip_identical",
        "token_sequence_integrity",
        "ledger_fixed_header",
    ]
    all_pass = all(criteria[name]["pass"] for name in required_pass)
    report = {
        "all_pass": all_pass,
        "scale": manifest.get("scale"),
        "dataset": {"n_files": manifest.get("n_files"),
                    "total_duration_min": manifest.get("total_duration_min"),
                    "total_tokens": manifest.get("total_tokens"),
                    "n_annotation_labels": len(labels),
                    "n_keyword_labels": n_kw},
        "metrics": {
            "word_boundary_within_100_ratio": round(boundary_ratio_100, 4),
            "word_median_max_err_ms": round(median_word_max, 2) if median_word_max else None,
            "word_median_pooled_err_ms": round(median_pooled, 2) if median_pooled else None,
            "keyword_within_150_ratio": round(kw_ratio_150, 4),
            "keyword_start_within_150_ratio": round(kw_start_ratio_150, 4),
            "coverage": round(coverage, 4),
            "low_conf_ratio": round(low_ratio, 4),
            "review_list_ratio": round(list_ratio, 4),
            "review_miss_rate": round(miss_rate, 4),
            "content_consistency": consistency["ratio"],
            "records_bytes": records_size,
        },
        "criteria": criteria,
        "bad_keywords": bad_keywords,
        "missed_bad_keywords": missed_bad,
        "content_detail": consistency,
    }
    paths.EVAL_REPORT_PATH.write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def print_summary(report: dict) -> None:
    m = report["metrics"]
    print("=" * 72)
    print("泵房强制对齐验收指标")
    print("=" * 72)
    print(f"数据集: {report['dataset']['n_files']} 段 / "
          f"{report['dataset']['total_duration_min']} min / "
          f"{report['dataset']['total_tokens']} 词 / "
          f"标注 {report['dataset']['n_annotation_labels']} "
          f"(关键词 {report['dataset']['n_keyword_labels']})")
    print(f"[普通字词] ±100ms 双边界比例 = {m['word_boundary_within_100_ratio']:.3f} "
          f"(>=0.80)  中位最大偏差 = {m['word_median_max_err_ms']} ms (<=60)")
    print(f"[关键词]   ±150ms 时刻比例 = {m['keyword_within_150_ratio']:.3f} "
          f"(>=0.85)  起点口径 = {m['keyword_start_within_150_ratio']:.3f}")
    print(f"[覆盖/低置信] coverage={m['coverage']:.3f} (>=0.92)  "
          f"low_conf={m['low_conf_ratio']:.3f} (<=0.12)  "
          f"comboB={report['criteria']['coverage_lowconf_combo_B']['pass']}")
    print(f"[清单] 占比={m['review_list_ratio']:.3f} (<=0.20)  "
          f"漏列率={m['review_miss_rate']:.3f} (<=0.05)  "
          f"与台账一致={report['criteria']['review_list_matches_ledger']['pass']}")
    print(f"[内容一致性] {m['content_consistency']:.3f} (>=0.90)")
    perf = report["criteria"]["perf_strict_0.5x_500MiB"]
    print(f"[性能] max 时延比={perf['max_time_ratio']} (<=0.5)  "
          f"max RSS={perf['max_rss_mib']} MiB (<=500)  "
          f"strict={perf['pass']} relaxed="
          f"{report['criteria']['perf_relaxed_0.7x_700MiB']['pass']}")
    print(f"[记录体积] {m['records_bytes']/1024/1024:.3f} MiB (<=6)  "
          f"往返一致={report['criteria']['roundtrip_identical']['pass']}")
    print("-" * 72)
    for name, crit in report["criteria"].items():
        mark = "PASS" if crit.get("pass") else "FAIL"
        print(f"  [{mark}] {name}")
    print("=" * 72)
    print("ALL_PASS =", report["all_pass"])
