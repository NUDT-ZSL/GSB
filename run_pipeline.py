"""命令行入口：生成样本（可选）并运行修复流水线，结论写入 SQLite。"""

import argparse

from guji_restore.pipeline import run_pipeline
from guji_restore.sample_gen import generate_samples


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--samples", default="samples", help="样本目录")
    ap.add_argument("--db", default="restore.db", help="SQLite 数据库路径")
    ap.add_argument("--generate", action="store_true", help="先生成确定性样本")
    args = ap.parse_args()

    if args.generate:
        generate_samples(args.samples)
        print("样本已生成: %s" % args.samples)

    result = run_pipeline(args.samples, args.db)
    cfg = result["config"]
    print("批次: %s (seq=%d) 入库: %s" % (cfg.batch_version, cfg.version_seq,
                                          result.get("db_status", "未写库")))
    print("顺序链方向: %s (%s)" % (result["direction"],
                                   result["direction_evidence"]["rule"]))
    for e in result["chain"]:
        if e["status"] == "missing_page":
            print("  [缺页] 位于 %s 与 %s 之间" % tuple(e["between"]))
        else:
            print("  位次 %s: %s status=%s edge_cost=%s fit=%smm"
                  % (e["position"], e["page_id"], e["status"],
                     e["edge_cost_in"], e["edge_fit_mm"]))
    conflict_pages = sorted({c["page_id"] for c in result["conflicts"]})
    print("冲突页: %s" % (conflict_pages or "无"))
    for p in result["defect_pairs"]:
        print("  缺损对 %s: %s(%s) <-> %s(%s) sim=%.3f res=%.2fmm conf=%.3f [%s]"
              % (p["pair_id"], p["page_a"], p["contour_a"], p["page_b"],
                 p["contour_b"], p["similarity"], p["residual_mm"],
                 p["confidence"], p["tier"]))


if __name__ == "__main__":
    main()
