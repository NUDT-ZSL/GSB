#!/usr/bin/env python3
"""验收测试：归并链完整性、近名异地不误并、重跑一致、错误码与目录更新标记。"""

import json
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RUN = os.path.join(ROOT, "run_batch.py")
DATA = os.path.join(ROOT, "data")

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    if cond:
        PASSED.append(name)
        print("PASS  %s" % name)
    else:
        FAILED.append(name)
        print("FAIL  %s  %s" % (name, detail))


def run_pipeline(data_dir, work_dir):
    return subprocess.run(
        [sys.executable, RUN, "run", "--data", data_dir,
         "--db", os.path.join(work_dir, "archive.db"),
         "--out", work_dir],
        capture_output=True, text=True, cwd=ROOT)


def load(work_dir, name):
    with open(os.path.join(work_dir, name), encoding="utf-8") as f:
        return json.load(f)


def main():
    tmp = tempfile.mkdtemp(prefix="archivist_test_")

    # 1. 完整批次：事件要素、归并链、近名异地
    w1 = os.path.join(tmp, "w1")
    r1 = run_pipeline(DATA, w1)
    check("完整批次退出码为0", r1.returncode == 0, r1.stderr[-300:])
    events = load(w1, "events.json")
    chains = load(w1, "chains.json")
    reviews = load(w1, "reviews.json")
    report = load(w1, "eval_report.json")

    check("人工标注核对准确率1.0", report.get("accuracy") == 1.0,
          json.dumps(report, ensure_ascii=False)[:300])
    check("无漏检无错绑",
          not report.get("missed") and not report.get("misbound"))

    p001 = [c for c in chains if c["entity_id"] == "P001"]
    check("P001归并链完整",
          p001 and p001[0]["chain"] == ["老盐仓", "盐仓巷", "新盐仓路"],
          json.dumps([c["chain"] for c in chains], ensure_ascii=False))
    check("P001两次改名接续无链中断", p001 and not p001[0]["breaks"])
    check("分散句证据并入同一链",
          p001 and len(p001[0]["transitions"]) == 2
          and all(len(t["evidence"]) >= 2 for t in p001[0]["transitions"]))

    entities = load(w1, "entities.json")
    check("城南盐仓巷独立为P002未误并",
          "P002" in entities and entities["P002"]["names"] == ["盐仓巷"]
          and "盐仓巷" in entities["P001"]["names"])
    check("疑似异地进入复核",
          any(r["type"] == "疑似异地" and "盐仓巷" in r["description"]
              for r in reviews))
    check("未登录近名（盐仓新巷）进入复核",
          any("盐仓新巷" in r["description"] for r in reviews))
    check("低置信事件指出具体编号",
          any(r["type"] == "低置信事件"
              and r.get("event_id") == "T04-S01-改过@4" for r in reviews))
    gaps = load(w1, "gaps.json")
    check("证据缺口含新名缺失",
          any(g["type"] == "新名缺失" for g in gaps))

    # 2. 重跑结果一致
    w2 = os.path.join(tmp, "w2")
    run_pipeline(DATA, w2)
    check("重跑事件表一致",
          load(w1, "events.json") == load(w2, "events.json"))
    check("重跑归并链一致",
          load(w1, "chains.json") == load(w2, "chains.json"))

    # 3. 标注缺失 → 业务错误码 + 非零退出 + 结果保留
    d3 = os.path.join(tmp, "data_missing")
    shutil.copytree(DATA, d3)
    os.remove(os.path.join(d3, "gold_events.json"))
    w3 = os.path.join(tmp, "w3")
    r3 = run_pipeline(d3, w3)
    check("标注缺失退出码为2", r3.returncode == 2, str(r3.returncode))
    check("标注缺失报E_GOLD_MISSING", "E_GOLD_MISSING" in r3.stderr)
    check("标注缺失时事件表仍保留", os.path.exists(os.path.join(w3, "events.json")))

    # 4. 标注格式不符 → 退出码3
    d4 = os.path.join(tmp, "data_bad")
    shutil.copytree(DATA, d4)
    with open(os.path.join(d4, "gold_events.json"), "w", encoding="utf-8") as f:
        f.write('{"gold_events": [{"transcript_id": "T01"}]}')
    w4 = os.path.join(tmp, "w4")
    r4 = run_pipeline(d4, w4)
    check("标注格式不符退出码为3", r4.returncode == 3, str(r4.returncode))
    check("标注格式不符报E_GOLD_FORMAT", "E_GOLD_FORMAT" in r4.stderr)

    # 5. 目录更新 → 依据旧目录判定标记
    d5 = os.path.join(tmp, "data_dirchange")
    shutil.copytree(DATA, d5)
    w5 = os.path.join(tmp, "w5")
    run_pipeline(d5, w5)
    with open(os.path.join(d5, "places_directory.json"), encoding="utf-8") as f:
        dirdata = json.load(f)
    dirdata["places"][0]["aliases"].append("盐仓口")
    dirdata["places"][1]["block"] = "城南二街区"
    with open(os.path.join(d5, "places_directory.json"), "w", encoding="utf-8") as f:
        json.dump(dirdata, f, ensure_ascii=False)
    r5 = run_pipeline(d5, w5)
    reviews5 = load(w5, "reviews.json")
    check("目录更新后标出依据旧目录判定",
          any(x["type"] == "依据旧目录判定" for x in reviews5),
          json.dumps(reviews5, ensure_ascii=False)[:300])
    archives5 = load(w5, "archives.json")
    check("旧目录判定记录带stale标记",
          any(a.get("stale_directory") for a in archives5))
    check("目录更新批次退出码为0", r5.returncode == 0, r5.stderr[-300:])

    # 6. 前缀检索
    q = subprocess.run([sys.executable, RUN, "query", "--prefix", "盐仓",
                        "--db", os.path.join(w1, "archive.db")],
                       capture_output=True, text=True, cwd=ROOT)
    check("前缀检索命中P001沿革档案",
          "新盐仓路" in q.stdout and "老盐仓 → 盐仓巷 → 新盐仓路" in q.stdout,
          q.stdout[:300])

    print("\n%d passed, %d failed" % (len(PASSED), len(FAILED)))
    shutil.rmtree(tmp, ignore_errors=True)
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
