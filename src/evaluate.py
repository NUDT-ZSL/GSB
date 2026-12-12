"""验收评估：对照金标与业务要求 1~8 逐项核算指标并给出 PASS/FAIL。"""
import json
import os
from collections import Counter

import numpy as np

from src import pipeline
from src.pipeline import DATA_DIR, OUT_DIR, build_segmenter, load_json

FRAGMENT_KINDS = {"NUMUNIT", "NUM", "UNIT", "SERIAL_EQUIP", "MODEL"}


def load_jsonl(path):
    rows = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            rows.append(json.loads(line))
    return rows


def boundaries(tokens):
    return [(t["s"], t["e"]) for t in tokens]


def check_req1(gold, pred_by_id, compounds):
    mismatched = 0
    compound_total = 0
    compound_split = 0
    for g in gold:
        pred = pred_by_id[g["id"]]
        if boundaries(pred["tokens"]) != boundaries(g["tokens"]):
            mismatched += 1
        gold_comp = [t for t in g["tokens"] if t["t"] in compounds]
        pred_spans = {(t["s"], t["e"], t["t"]) for t in pred["tokens"]}
        for t in gold_comp:
            compound_total += 1
            if (t["s"], t["e"], t["t"]) not in pred_spans:
                compound_split += 1
    n = len(gold)
    return {
        "boundary_mismatch_ratio": mismatched / n,
        "compound_split_ratio": compound_split / max(compound_total, 1),
        "pass": mismatched / n <= 0.03 and compound_split / max(compound_total, 1) <= 0.02,
        "detail": f"切分不一致 {mismatched}/{n}；复合被切开 {compound_split}/{compound_total}",
    }


def check_req2(gold, pred_by_id):
    total = 0
    correct = 0
    for g in gold:
        pred = pred_by_id[g["id"]]
        pred_frags = {(t["s"], t["e"], t["t"], t["p"]) for t in pred["tokens"]
                      if t["kind"] in FRAGMENT_KINDS}
        for t in g["tokens"]:
            if t["kind"] in FRAGMENT_KINDS:
                total += 1
                if (t["s"], t["e"], t["t"], t["p"]) in pred_frags:
                    correct += 1
    mismatch = total - correct
    return {
        "fragment_mismatch_ratio": mismatch / max(total, 1),
        "fragment_correct_ratio": correct / max(total, 1),
        "pass": mismatch / max(total, 1) <= 0.02 and correct / max(total, 1) >= 0.95,
        "detail": f"序号/单位/型号片段 处置正确 {correct}/{total}",
    }


def check_req3(gold, pred_by_id, preds, compounds, n_records):
    gold_oov_total = 0
    agree = 0
    for g in gold:
        pred = pred_by_id[g["id"]]
        pred_oov = Counter((t["t"], t["p"]) for t in pred["oov"])
        gold_oov = Counter((t["t"], t["p"]) for t in g["tokens"] if t["kind"] == "OOV")
        for key, cnt in gold_oov.items():
            gold_oov_total += cnt
            agree += min(cnt, pred_oov.get(key, 0))
    pred_oov_all = [t for p in preds for t in p["oov"]]
    compound_as_oov = sum(1 for t in pred_oov_all if t["t"] in compounds)
    total_oov = len(pred_oov_all)
    return {
        "oov_agree_ratio": agree / max(gold_oov_total, 1),
        "compound_as_oov_ratio": compound_as_oov / max(total_oov, 1),
        "oov_total": total_oov,
        "oov_cap": 1.5 * n_records,
        "pass": (agree / max(gold_oov_total, 1) >= 0.90
                 and compound_as_oov / max(total_oov, 1) <= 0.05
                 and total_oov <= 1.5 * n_records),
        "detail": f"未登录词一致 {agree}/{gold_oov_total}；复合误入未登录 {compound_as_oov}/{total_oov}；"
                  f"总量 {total_oov} <= {1.5 * n_records:.0f}",
    }


def check_req4(preds, n_records):
    bad_entries = 0
    n_amb_records = 0
    for p in preds:
        if p["ambiguity"]:
            n_amb_records += 1
        text = p["text"]
        for a in p["ambiguity"]:
            s, e = a["span"]
            ok = text[s:e] == a["text"] and len(a["candidates"]) >= 2
            if ok:
                for cand in a["candidates"]:
                    pos = s
                    for tok in cand:
                        if tok["s"] != pos or text[tok["s"]:tok["e"]] != tok["t"]:
                            ok = False
                            break
                        pos = tok["e"]
                    if pos != e:
                        ok = False
            if ok:
                chosen = a["candidates"][a["chosen"]]
                chosen_spans = [(t["s"], t["e"], t["t"]) for t in chosen]
                seq = [(t["s"], t["e"], t["t"]) for t in p["tokens"]
                       if t["s"] >= s and t["e"] <= e]
                if seq != chosen_spans:
                    ok = False
            if not ok:
                bad_entries += 1
    ratio = n_amb_records / n_records
    return {
        "bad_ambiguity_entries": bad_entries,
        "ambiguity_record_ratio": ratio,
        "pass": bad_entries == 0 and ratio <= 0.05,
        "detail": f"非法歧义条目 {bad_entries}；歧义记录占比 {ratio:.4f}（{n_amb_records}/{n_records}）",
    }


def check_req5(gold, pred_by_id, seg, corpus):
    gold_agg = Counter((g["subitem"], g["cond"]) for g in gold)
    pred_agg = Counter()
    for g in gold:
        p = pred_by_id[g["id"]]
        pred_agg[(p["subitem"], p["cond"])] += 1
    agg_diff = sum(1 for k in set(gold_agg) | set(pred_agg)
                   if gold_agg.get(k, 0) != pred_agg.get(k, 0))
    nondeterministic = 0
    for rec in corpus:
        p = seg.segment(rec["text"])
        q = seg.segment("".join(t["t"] for t in p))
        if boundaries(p) != boundaries(q) or [t["t"] for t in p] != [t["t"] for t in q]:
            nondeterministic += 1
    return {
        "aggregation_diff_conditions": agg_diff,
        "nondeterministic_records": nondeterministic,
        "pass": agg_diff == 0 and nondeterministic == 0,
        "detail": f"聚合差异工况数 {agg_diff}；重切分不一致记录 {nondeterministic}/{len(corpus)}",
    }


def check_req6(preds, out_dir):
    missing_version = sum(1 for p in preds
                          if not p.get("lexicon_version") or not p.get("extension_version"))
    vdiff = load_json(os.path.join(out_dir, "version_diff.json"))
    bad_diff = 0
    for rec in vdiff["records"]:
        for d in rec["diffs"]:
            if not d.get("v1") or not d.get("v2") or d["v1"] == d["v2"]:
                bad_diff += 1
        if rec.get("version_combo") != ["v1+v1", "v2+v2"]:
            bad_diff += 1
    pred_ids_with_diff = {p["id"] for p in preds if p.get("version_diff")}
    filed_ids = {r["id"] for r in vdiff["records"]}
    return {
        "records_missing_version": missing_version,
        "bad_version_diff_entries": bad_diff,
        "version_diff_records": len(filed_ids),
        "pass": (missing_version == 0 and bad_diff == 0
                 and pred_ids_with_diff == filed_ids and len(filed_ids) > 0),
        "detail": f"缺版本标注 {missing_version}；非法版本差异 {bad_diff}；"
                  f"版本差异记录 {len(filed_ids)} 条",
    }


def check_req7(report):
    t, m = report["elapsed_sec"], report["peak_rss_mib"]
    combo_a = t <= 90 and m <= 384
    combo_b = t <= 150 and m <= 256
    return {
        "elapsed_sec": t,
        "peak_rss_mib": m,
        "combo_a_90s_384MiB": combo_a,
        "combo_b_150s_256MiB": combo_b,
        "pass": combo_a and combo_b,
        "detail": f"耗时 {t}s / 峰值内存 {m} MiB",
    }


def check_req8():
    """各版本组合下：按工况分组条数合计 == 该版本实际聚合记录数，且视图数据一致。"""
    from src.view import ensure_result, group_view
    bad_groups = 0
    combos = [("v1", "v1"), ("v2", "v2")]
    details = []
    for lex, ext in combos:
        path = ensure_result(lex, ext)
        records = load_jsonl(path)
        view = group_view(records)
        for sub, grp in view.items():
            n_actual = sum(1 for r in records if r["subitem"] == sub)
            if sum(grp["conditions"].values()) != n_actual:
                bad_groups += 1
        details.append(f"{lex}+{ext}: {len(records)} 条, {len(view)} 个分项口径")
    return {
        "inconsistent_groups": bad_groups,
        "pass": bad_groups == 0,
        "detail": "；".join(details),
    }


def main():
    report = load_json(os.path.join(OUT_DIR, "run_report.json"))
    tag = f"{report['lexicon_version']}_{report['extension_version']}"
    preds = load_jsonl(os.path.join(OUT_DIR, f"result_{tag}.jsonl"))
    pred_by_id = {p["id"]: p for p in preds}
    gold = load_jsonl(os.path.join(DATA_DIR, "gold.jsonl"))
    corpus = load_jsonl(os.path.join(DATA_DIR, "corpus.jsonl"))
    n_records = len(corpus)

    _, extension = pipeline.load_config(report["lexicon_version"], report["extension_version"])
    compounds = {c["term"] for c in extension["compounds"]}
    seg = build_segmenter(report["lexicon_version"], report["extension_version"])

    results = {
        "1_切分与复合保护": check_req1(gold, pred_by_id, compounds),
        "2_序号单位型号处置": check_req2(gold, pred_by_id),
        "3_未登录词": check_req3(gold, pred_by_id, preds, compounds, n_records),
        "4_歧义清单": check_req4(preds, n_records),
        "5_聚合与确定性": check_req5(gold, pred_by_id, seg, corpus),
        "6_版本标注": check_req6(preds, OUT_DIR),
        "7_资源约束": check_req7(report),
        "8_视图聚合一致": check_req8(),
    }
    pass_vec = np.array([r["pass"] for r in results.values()], dtype=bool)
    all_pass = bool(pass_vec.all())
    print(f"语料 {n_records} 条，金标 {len(gold)} 条，版本 "
          f"{report['lexicon_version']}+{report['extension_version']}")
    for name, r in results.items():
        print(f"[{'PASS' if r['pass'] else 'FAIL'}] 要求{name}: {r['detail']}")
    print(f"总体: {'PASS' if all_pass else 'FAIL'}（{int(pass_vec.sum())}/{pass_vec.size} 项通过）")
    return 0 if all_pass else 1


if __name__ == "__main__":
    raise SystemExit(main())
