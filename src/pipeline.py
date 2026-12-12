"""整批离线处理流水线。

读取 data/corpus.jsonl，在指定词表/扩展声明版本下输出：
- out/result_{lex}_{ext}.jsonl   逐条带字符偏移的规范化用语序列与词类
- out/oov_{lex}_{ext}.json       未登录词清单
- out/ambiguity_{lex}_{ext}.json 歧义清单（含 >=2 候选与真实字符区间）
- out/aggregation_{lex}_{ext}.json 按分项口径 x 运行工况的聚合条数
- out/version_diff.json          版本差异标注（两版用语对照，可定位版本组合）
- out/run_report.json            耗时与峰值常驻内存
"""
import json
import os
import resource
import time

from src.segmenter import Segmenter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(ROOT, "data")
OUT_DIR = os.path.join(ROOT, "out")
VERSIONS = ("v1", "v2")
DEFAULT_LEX = "v2"
DEFAULT_EXT = "v2"


def load_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def load_config(lex_ver, ext_ver, data_dir=DATA_DIR):
    lexicon = load_json(os.path.join(data_dir, f"lexicon_{lex_ver}.json"))
    extension = load_json(os.path.join(data_dir, f"extension_{ext_ver}.json"))
    return lexicon, extension


def build_segmenter(lex_ver, ext_ver, data_dir=DATA_DIR):
    lexicon, extension = load_config(lex_ver, ext_ver, data_dir)
    return Segmenter(lexicon, extension)


def token_texts(tokens):
    return [t["t"] for t in tokens]


def sensitive_surfaces(data_dir=DATA_DIR):
    """比对 v1+v1 与 v2+v2 两套版本组合，找出切分结果不同的用语表面串。"""
    seg_a = build_segmenter("v1", "v1", data_dir)
    seg_b = build_segmenter("v2", "v2", data_dir)
    terms = set(seg_a.word_info) | set(seg_b.word_info)
    surfaces = []
    for term in sorted(terms):
        ta = token_texts(seg_a.segment(term))
        tb = token_texts(seg_b.segment(term))
        if ta != tb:
            surfaces.append({"surface": term, "v1": ta, "v2": tb})
    return surfaces


def extract_keys(tokens):
    sub = next((t["t"] for t in tokens if t["p"] == "SUBITEM"), None)
    cond = next((t["t"] for t in tokens if t["p"] == "COND"), None)
    return sub, cond


def aggregate(records):
    """records: 可迭代的输出记录。返回 {subitem: {cond: count}} 及分布统计。"""
    agg = {}
    oov_dist = {}
    amb_dist = {}
    for rec in records:
        sub, cond = rec["subitem"], rec["cond"]
        agg.setdefault(sub, {}).setdefault(cond, 0)
        agg[sub][cond] += 1
        oov_dist.setdefault(sub, 0)
        amb_dist.setdefault(sub, 0)
        oov_dist[sub] += len(rec["oov"])
        amb_dist[sub] += len(rec["ambiguity"])
    return {"counts": agg, "oov": oov_dist, "ambiguity": amb_dist}


def run_pipeline(lex_ver=DEFAULT_LEX, ext_ver=DEFAULT_EXT,
                 data_dir=DATA_DIR, out_dir=OUT_DIR, write=True):
    t0 = time.perf_counter()
    os.makedirs(out_dir, exist_ok=True)
    seg = build_segmenter(lex_ver, ext_ver, data_dir)
    surfaces = sensitive_surfaces(data_dir)

    tag = f"{lex_ver}_{ext_ver}"
    result_path = os.path.join(out_dir, f"result_{tag}.jsonl")
    oov = []
    ambiguity = []
    version_diff_records = []
    agg_records = []

    corpus_path = os.path.join(data_dir, "corpus.jsonl")
    out_f = open(result_path, "w", encoding="utf-8") if write else None
    n = 0
    with open(corpus_path, encoding="utf-8") as f:
        for line in f:
            rec = json.loads(line)
            text = rec["text"]
            tokens = seg.segment(text)
            amb = seg.find_ambiguity(text, tokens)
            sub, cond = extract_keys(tokens)
            rec_oov = [t for t in tokens if t.get("kind") == "OOV"]
            vdiff = [s for s in surfaces if s["surface"] in text]
            out_rec = {
                "id": rec["id"],
                "text": text,
                "lexicon_version": lex_ver,
                "extension_version": ext_ver,
                "tokens": tokens,
                "oov": rec_oov,
                "ambiguity": amb,
                "subitem": sub,
                "cond": cond,
            }
            if vdiff:
                out_rec["version_diff"] = vdiff
                version_diff_records.append({
                    "id": rec["id"],
                    "version_combo": ["v1+v1", "v2+v2"],
                    "diffs": vdiff,
                })
            for t in rec_oov:
                oov.append({"id": rec["id"], "s": t["s"], "e": t["e"], "t": t["t"], "p": t["p"]})
            for a in amb:
                ambiguity.append({"id": rec["id"], **a})
            agg_records.append({"subitem": sub, "cond": cond,
                                "oov": rec_oov, "ambiguity": amb})
            if out_f:
                out_f.write(json.dumps(out_rec, ensure_ascii=False) + "\n")
            n += 1
    if out_f:
        out_f.close()

    agg = aggregate(agg_records)
    report = {
        "records": n,
        "lexicon_version": lex_ver,
        "extension_version": ext_ver,
    }
    if write:
        with open(os.path.join(out_dir, f"oov_{tag}.json"), "w", encoding="utf-8") as f:
            json.dump({"version": report, "entries": oov}, f, ensure_ascii=False)
        with open(os.path.join(out_dir, f"ambiguity_{tag}.json"), "w", encoding="utf-8") as f:
            json.dump({"version": report, "entries": ambiguity}, f, ensure_ascii=False)
        with open(os.path.join(out_dir, f"aggregation_{tag}.json"), "w", encoding="utf-8") as f:
            json.dump({"version": report, **agg}, f, ensure_ascii=False, indent=1)
        with open(os.path.join(out_dir, "version_diff.json"), "w", encoding="utf-8") as f:
            json.dump({"surfaces": surfaces, "records": version_diff_records},
                      f, ensure_ascii=False, indent=1)

    elapsed = time.perf_counter() - t0
    peak_mib = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0
    run_report = {
        **report,
        "elapsed_sec": round(elapsed, 3),
        "peak_rss_mib": round(peak_mib, 1),
        "oov_entries": len(oov),
        "ambiguity_entries": len(ambiguity),
        "version_diff_records": len(version_diff_records),
    }
    if write:
        with open(os.path.join(out_dir, "run_report.json"), "w", encoding="utf-8") as f:
            json.dump(run_report, f, ensure_ascii=False, indent=1)
    return run_report


if __name__ == "__main__":
    rep = run_pipeline()
    print(json.dumps(rep, ensure_ascii=False, indent=1))
