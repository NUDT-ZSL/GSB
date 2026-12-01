#!/usr/bin/env python3
"""验收脚本：
1. 人工标注核对分类与归因；
2. 同一输入重复执行，输出逐字段一致；
3. 异常片段按 E_xxx 隔离，不进入可信清单；
4. 清单/模型版本变化时报告标注新指纹并重算；
5. 可信清单与复核清单互斥且并集覆盖全部片段。
"""

import csv
import json
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(ROOT, "data")

FAILURES = []


def check(name, ok, detail=""):
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" - {detail}" if detail else ""))
    if not ok:
        FAILURES.append(name)


def run_pipeline(input_dir, out_dir, extra=None):
    cmd = [sys.executable, os.path.join(ROOT, "run_pipeline.py"),
           "--input", input_dir, "--output", out_dir] + (extra or [])
    subprocess.run(cmd, check=True, capture_output=True, text=True)


def read_csv(path):
    with open(path, newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def dir_bytes(path):
    out = {}
    for fname in sorted(os.listdir(path)):
        with open(os.path.join(path, fname), "rb") as fh:
            out[fname] = fh.read()
    return out


def main():
    tmp = tempfile.mkdtemp(prefix="rfi_verify_")
    out_a, out_b = os.path.join(tmp, "out_a"), os.path.join(tmp, "out_b")
    run_pipeline(DATA, out_a)
    run_pipeline(DATA, out_b)

    # 1. 重跑逐字段一致
    check("重跑输出逐字段一致", dir_bytes(out_a) == dir_bytes(out_b))

    report = json.load(open(os.path.join(out_a, "report.json"), encoding="utf-8"))
    fused = {r["segment_id"]: r for r in read_csv(os.path.join(out_a, "fused_results.csv"))}
    labels = {r["segment_id"]: r for r in read_csv(os.path.join(DATA, "labels.csv"))}

    # 2. 人工标注核对分类
    checked = [s for s, lab in labels.items()
               if s in fused and fused[s]["final_label"] != "ERROR"]
    correct = [s for s in checked if fused[s]["final_label"] == labels[s]["true_label"]]
    check("人工标注分类核对", len(correct) == len(checked),
          f"{len(correct)}/{len(checked)}")

    # 3. 高分歧片段归因核对
    attr = read_csv(os.path.join(out_a, "attribution.csv"))
    best = {}
    for r in attr:
        if r["rank"] == "1":
            best[r["segment_id"]] = r["source_id"]
    attr_ok, attr_detail = True, []
    for sid, src in best.items():
        want = labels[sid]["true_source"]
        if want != "-" and src != want:
            attr_ok = False
            attr_detail.append(f"{sid}:归因{src}!={want}")
    check("高分歧片段归因核对", attr_ok, "; ".join(attr_detail) or f"{len(best)}个片段已归因")
    check("未归因片段给出排除原因",
          any(r["source_id"] == "UNATTRIBUTED" and r["exclusion_reasons"] for r in attr))

    # 4. 清单互斥且完备
    trusted = {r["segment_id"] for r in read_csv(os.path.join(out_a, "trusted_signals.csv"))}
    review = {r["segment_id"] for r in read_csv(os.path.join(out_a, "review_list.csv"))}
    all_seg = set(labels)
    check("两份清单互斥", not (trusted & review))
    check("两清单并集覆盖全部片段", trusted | review == all_seg,
          f"trusted={len(trusted)} review={len(review)} total={len(all_seg)}")

    # 5. 异常隔离
    errs = read_csv(os.path.join(out_a, "errors.csv"))
    err_segs = {r["segment_id"] for r in errs if r["segment_id"]}
    check("E_101/E_102 错误记录",
          {"E_101", "E_102"} <= {r["error_code"] for r in errs})
    check("异常片段未进入可信清单", not (err_segs & trusted),
          f"异常片段={sorted(err_segs)}")
    check("异常片段进入复核清单", err_segs <= review)

    # 6. 版本指纹与重算
    fp = report["input_fingerprints"]
    check("报告含模型与清单版本指纹",
          bool(fp["models"]) and bool(fp["rfi_catalog"]) and bool(report["run_fingerprint"]))

    data_v2 = os.path.join(tmp, "data_v2")
    shutil.copytree(DATA, data_v2)
    cat_path = os.path.join(data_v2, "rfi_catalog.json")
    cat = json.load(open(cat_path, encoding="utf-8"))
    cat["version"] = "1.0.1"
    json.dump(cat, open(cat_path, "w", encoding="utf-8"), indent=2, sort_keys=True)
    for mname in os.listdir(os.path.join(data_v2, "models")):
        mp = os.path.join(data_v2, "models", mname)
        m = json.load(open(mp, encoding="utf-8"))
        m["compatible_catalog_versions"].append("1.0.1")
        json.dump(m, open(mp, "w", encoding="utf-8"), indent=2, sort_keys=True)
    out_v2 = os.path.join(tmp, "out_v2")
    run_pipeline(data_v2, out_v2)
    rep_v2 = json.load(open(os.path.join(out_v2, "report.json"), encoding="utf-8"))
    check("清单版本变化后报告标注新指纹",
          rep_v2["input_fingerprints"]["rfi_catalog"] != fp["rfi_catalog"]
          and rep_v2["versions"]["rfi_catalog"] == "1.0.1")
    check("版本变化后结果以新版本重算",
          not any(e["code"] == "E_201" for e in rep_v2["errors"])
          and rep_v2["counts"]["segments_total"] == report["counts"]["segments_total"])

    # 7. 模型与清单版本不匹配 -> E_201，全部片段隔离出可信清单
    data_bad = os.path.join(tmp, "data_bad")
    shutil.copytree(DATA, data_bad)
    cat_path = os.path.join(data_bad, "rfi_catalog.json")
    cat = json.load(open(cat_path, encoding="utf-8"))
    cat["version"] = "9.9.9"
    json.dump(cat, open(cat_path, "w", encoding="utf-8"), indent=2, sort_keys=True)
    out_bad = os.path.join(tmp, "out_bad")
    run_pipeline(data_bad, out_bad)
    rep_bad = json.load(open(os.path.join(out_bad, "report.json"), encoding="utf-8"))
    trusted_bad = read_csv(os.path.join(out_bad, "trusted_signals.csv"))
    check("版本不匹配记录E_201",
          any(e["code"] == "E_201" for e in rep_bad["errors"]))
    check("版本不匹配时可信清单为空", len(trusted_bad) == 0)

    # 8. 分歧度类型区分（降低阈值应出现 PROB_DIVERGENCE）
    out_t = os.path.join(tmp, "out_t")
    run_pipeline(DATA, out_t, extra=["--threshold", "0.3"])
    types = {r["type"] for r in read_csv(os.path.join(out_t, "disagreement.csv"))}
    check("分歧度区分标签冲突与概率差距",
          "LABEL_CONFLICT" in types and "PROB_DIVERGENCE" in types,
          f"types={sorted(types)}")

    shutil.rmtree(tmp, ignore_errors=True)
    print()
    if FAILURES:
        print(f"验收失败 {len(FAILURES)} 项: {FAILURES}")
        sys.exit(1)
    print("全部验收项通过")


if __name__ == "__main__":
    main()
