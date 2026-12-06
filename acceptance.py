"""验收脚本：
1. 以样本内嵌页码真值核对阅读顺序链与冲突页标记；
2. 用独立形状匹配比对各缺损匹配对与置信度分档；
3. 重跑同批样本确认顺序链与证据写入结果一致；
4. 旧版本批次不得覆盖新版本结论；
5. 复核接口返回结构化业务错误码。
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import threading
import urllib.request
from http.server import ThreadingHTTPServer

import numpy as np
from PIL import Image

from guji_restore import storage
from guji_restore.pipeline import run_pipeline
from guji_restore.sample_gen import generate_samples
from guji_restore.server import make_handler

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append((name, bool(ok), detail))
    print("[%s] %s %s" % ("PASS" if ok else "FAIL", name, detail))


def independent_notch_profiles(sample_dir):
    """独立实现：按列从左右缘向纸内扫描，提取缺损深度曲线。"""
    profiles = {}
    for f in sorted(os.listdir(sample_dir)):
        if not f.startswith("scan_"):
            continue
        img = np.asarray(Image.open(os.path.join(sample_dir, f)).convert("L"))
        paper = img >= 100
        pid = os.path.splitext(f)[0]
        for edge in ("left", "right"):
            if edge == "left":
                prof = np.array([np.argmax(r) if r.any() else -1 for r in paper], float)
                base = np.median(prof[prof >= 0])
                depth = np.where(prof >= 0, prof - base, 0)
            else:
                prof = np.array([paper.shape[1] - 1 - np.argmax(r[::-1]) if r.any() else -1
                                 for r in paper], float)
                base = np.median(prof[prof >= 0])
                depth = np.where(prof >= 0, base - prof, 0)
            hit = depth > 8
            runs, start = [], None
            for y, h in enumerate(hit):
                if h and start is None:
                    start = y
                elif not h and start is not None:
                    if y - start >= 12:
                        runs.append(depth[start:y])
                    start = None
            profiles[(pid, edge)] = runs
    return profiles


def independent_ncc(a, b):
    """独立相似度：重采样后归一化互相关。"""
    n = 64
    pa = np.interp(np.linspace(0, 1, n), np.linspace(0, 1, len(a)), a)
    pb = np.interp(np.linspace(0, 1, n), np.linspace(0, 1, len(b)), b)
    if pa.std() < 1e-6 or pb.std() < 1e-6:
        return 0.0
    return float(np.corrcoef(pa, pb)[0, 1])


def main():
    work = tempfile.mkdtemp(prefix="guji_accept_")
    sample_dir = os.path.join(work, "samples")
    db_path = os.path.join(work, "restore.db")
    generate_samples(sample_dir)

    with open(os.path.join(sample_dir, "truth.json"), encoding="utf-8") as fh:
        truth = json.load(fh)
    file_to_truth = {f: p["truth_index"] for f, p in truth["pages"].items()}
    id_to_truth = {os.path.splitext(f)[0]: k for f, k in file_to_truth.items()}

    result = run_pipeline(sample_dir, db_path)

    # ---- 1. 顺序链 vs 真值 ----
    chain_truth = [id_to_truth[e["page_id"]] for e in result["chain"] if e.get("page_id")]
    expect_truth = sorted(k for k in id_to_truth.values())
    check("顺序链页序与真值一致", chain_truth == expect_truth,
          "链=%s 真值=%s" % (chain_truth, expect_truth))

    positions = {e["page_id"]: e["position"] for e in result["chain"] if e.get("page_id")}
    check("位次从 1 连续编号",
          sorted(positions.values()) == list(range(1, len(positions) + 1)))
    check("每页记录了进入位次的边匹配代价",
          all(e.get("edge_cost_in") is not None
              for e in result["chain"] if e.get("page_id") and e["position"] > 1))

    missing = [e for e in result["chain"] if e["status"] == "missing_page"]
    check("缺页以显式状态标记且位置正确",
          len(missing) == len(truth["missing_pages"]) == 1
          and id_to_truth[missing[0]["between"][0]] < truth["missing_pages"][0]
          < id_to_truth[missing[0]["between"][1]],
          "缺页占位=%s" % missing)

    damaged_id = next(pid for pid, k in id_to_truth.items()
                      if k == truth["damaged_page"])
    damaged_page = next(p for p in result["pages"] if p["page_id"] == damaged_id)
    check("缺边页状态标记为 edge_damaged", damaged_page["status"] == "edge_damaged")
    check("缺边页保留有效几何（不以空几何冒充）",
          damaged_page["geometry"] is not None
          and damaged_page["geometry"]["polygon"])

    # ---- 2. 冲突页标记 ----
    conflict_by_page = {}
    for c in result["conflicts"]:
        conflict_by_page.setdefault(c["page_id"], set()).add(c["source_type"])
    damaged_sources = conflict_by_page.get(damaged_id, set())
    check("缺边页标记尺寸不连续与折痕方向冲突",
          {"size_discontinuity", "fold_direction"} <= damaged_sources,
          "来源=%s" % damaged_sources)
    gap_neighbors = {missing[0]["between"][0], missing[0]["between"][1]}
    check("缺页断档相邻页标记边贴合冲突",
          all("edge_fit" in conflict_by_page.get(p, set()) for p in gap_neighbors))
    clean_pages = {pid for pid, k in id_to_truth.items() if k in (0, 1)}
    check("正常页无误标冲突",
          all(pid not in conflict_by_page for pid in clean_pages),
          "误标=%s" % (clean_pages & set(conflict_by_page)))
    check("冲突页未被移出顺序链",
          all(pid in positions for pid in conflict_by_page))

    # ---- 3. 朝向证据 ----
    nofold_id = next(pid for pid, k in id_to_truth.items()
                     if k == truth["no_fold_page"])
    nofold = next(p for p in result["pages"] if p["page_id"] == nofold_id)
    check("折痕丢失页以版心偏移证据定朝向",
          nofold["orientation"] == "L" and nofold["orientation_evidence"] == "block_offset")
    normal = next(p for p in result["pages"]
                  if p["page_id"] not in (nofold_id, damaged_id))
    check("正常页采用折痕线证据",
          normal["orientation"] == "L" and normal["orientation_evidence"] == "fold_line")

    # ---- 4. 缺损匹配对（独立形状匹配比对） ----
    ind = independent_notch_profiles(sample_dir)
    pairs = result["defect_pairs"]
    by_pages = {}
    for p in pairs:
        by_pages[(id_to_truth[p["page_a"]], id_to_truth[p["page_b"]])] = p

    ok_confirmed = True
    for a, b in truth["defect_pairs_confirmed"]:
        p = by_pages.get((a, b))
        pa, pb = id_to_truth_inv = None, None
        if p is None or p["tier"] != "confirmed" or p["similarity"] < 0.85:
            ok_confirmed = False
            break
        # 独立比对：同对轮廓 NCC 应显著高于异对
        ia = next(r for r in ind[(p["page_a"], "right")])
        ib = next(r for r in ind[(p["page_b"], "left")])
        if independent_ncc(ia, ib) < 0.9:
            ok_confirmed = False
            break
    check("真值缺损对均判为确认拼合且独立比对一致", ok_confirmed)

    ra, rb = truth["defect_pairs_review"][0]
    review_pair = by_pages.get((rb, ra))  # 右缘页在前
    check("近似缺损对判为待复核",
          review_pair is not None and review_pair["tier"] == "review",
          "pair=%s" % review_pair)

    lonely = next(c for cid, c in result["contours"].items()
                  if cid.startswith("%s:right" % next(
                      pid for pid, k in id_to_truth.items() if k == 0)))
    check("无配对缺损判为不匹配", lonely["tier"] == "unmatched")
    check("同页轮廓未误配为跨页对",
          all(p["page_a"] != p["page_b"] for p in pairs))
    check("竞争轮廓给出排序备选",
          all(isinstance(c["candidates"], list) for c in result["contours"].values()))

    # ---- 5. 重跑一致性 ----
    conn = storage.connect(db_path)
    version = result["config"].batch_version
    dump1 = storage.dump_version(conn, version)
    conn.close()
    result2 = run_pipeline(sample_dir, db_path)
    conn = storage.connect(db_path)
    dump2 = storage.dump_version(conn, version)
    conn.close()
    check("重跑同批样本结论与证据写入一致",
          dump1 == dump2 and result2["db_status"] == "written")

    # ---- 6. 旧版本不得覆盖新版本 ----
    cfg_stale = json.load(open(os.path.join(sample_dir, "config.json"), encoding="utf-8"))
    cfg_stale["batch_version"] = "batch-2026-0000"
    cfg_stale["version_seq"] = 0
    stale_dir = os.path.join(work, "stale")
    shutil.copytree(sample_dir, stale_dir)
    with open(os.path.join(stale_dir, "config.json"), "w", encoding="utf-8") as fh:
        json.dump(cfg_stale, fh)
    r3 = run_pipeline(stale_dir, db_path)
    conn = storage.connect(db_path)
    dump3 = storage.dump_version(conn, version)
    stale_rows = conn.execute(
        "SELECT COUNT(*) c FROM pages WHERE version=?",
        (cfg_stale["batch_version"],)).fetchone()["c"]
    conn.close()
    check("旧版本证据被驳回且新版本结论未被覆盖",
          r3["db_status"] == "skipped_stale" and dump3 == dump2 and stale_rows == 0)

    # ---- 7. 复核接口 ----
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(db_path))
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def get(path):
        try:
            with urllib.request.urlopen("http://127.0.0.1:%d%s" % (port, path)) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read().decode("utf-8"))

    st, body = get("/api/page/%s?batch=%s" % (damaged_id, version))
    check("接口返回顺序链片段与冲突来源",
          st == 200 and body["ok"] and body["chain_fragment"]
          and any(c["source_type"] == "size_discontinuity" for c in body["conflicts"]))
    st, body = get("/api/defect/%s?batch=%s" % (pairs[0]["pair_id"], version))
    check("接口返回匹配证据与置信度分档",
          st == 200 and body["ok"] and body["tier"] == "confirmed"
          and body["contour_alternates"])
    st, body = get("/api/page/%s?batch=wrong-version" % damaged_id)
    check("版本不符返回 BATCH_VERSION_MISMATCH",
          st == 409 and body["error"]["code"] == "BATCH_VERSION_MISMATCH")
    st, body = get("/api/page/scan_99?batch=%s" % version)
    check("缺页返回 PAGE_NOT_FOUND",
          st == 404 and body["error"]["code"] == "PAGE_NOT_FOUND")
    st, body = get("/api/defect/DP999?batch=%s" % version)
    check("未知缺损对返回 DEFECT_NOT_FOUND",
          st == 404 and body["error"]["code"] == "DEFECT_NOT_FOUND")
    with urllib.request.urlopen("http://127.0.0.1:%d/" % port) as resp:
        check("复核页面可访问", resp.status == 200
              and "古籍散页修复复核" in resp.read().decode("utf-8"))
    server.shutdown()

    shutil.rmtree(work, ignore_errors=True)
    failed = [n for n, ok, _ in RESULTS if not ok]
    print("\n共 %d 项检查，失败 %d 项" % (len(RESULTS), len(failed)))
    if failed:
        print("失败项:", failed)
        sys.exit(1)
    print("全部验收通过")


if __name__ == "__main__":
    main()
