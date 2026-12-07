"""Command line interface: run / query / verify the relighting checks."""

import argparse
import json
import sys

from . import db
from .pipeline import (evidence_signature, ledger_signature, run_pipeline)


def _fmt_vec(v, nd=3):
    return "(" + ", ".join(f"{x:+.3f}" for x in v[:nd]) + ")"


def print_report(res):
    print(f"== 方案 {res['plan']} (藏品 {res['artifact']}) "
          f"run_id={res.get('run_id', '-')} ==")
    print(f"输入摘要 hash: {res['input_hash'][:16]}…  "
          f"缺失测量记录: {res['input_summary']['missing_measurements'] or '无'}")
    print("\n-- 逐视角双灯光源参数表 --")
    for view, table in res["light_tables"].items():
        for e in table:
            tag = "有效" if e["valid"] else f"无效({e['reason']})"
            lux = f"{e['lux']:8.1f} lx" if e["valid"] else "     —    "
            cct = f"{e['cct']:.0f}K" if e["cct"] else "—"
            print(f"  {view:5s} 灯{e['lamp']}: dir={_fmt_vec(e['direction'])}"
                  f"  {lux}  {cct:>6s}  {tag}")
    print("\n-- 真值核对 (重照明 vs 样本内嵌真值) --")
    for r in res["truth_rows"]:
        print(f"  {r['view']:5s} 光向误差 {r['lamp_dir_err_deg']:6.3f}°  "
              f"阴影方向误差 {r['shadow_err_deg']:6.2f}°  "
              f"高光质心误差 {r['highlight_err_px']:5.2f} px")
    print("\n-- 主实现 vs 独立参考实现 --")
    for r in res["ref_rows"]:
        print(f"  {r['view']:5s} 阴影方向偏差 {r['ref_shadow_diff_deg']:6.3f}°  "
              f"高光质心偏差 {r['ref_highlight_diff_px']:5.3f} px")
    print("\n-- 跨视角一致性归因表 --")
    for r in res["pair_rows"]:
        print(f"  {r['pair']:11s} 阴影夹角 模型 {r['shadow_angle_model_deg']:6.2f}°"
              f" / 采集 {r['shadow_angle_acquired_deg']:6.2f}°"
              f" (残差 {r['shadow_angle_discrepancy_deg']:5.2f}°)  "
              f"高光偏移 模型 {r['highlight_offset_model_m']*1000:5.1f}mm"
              f" / 采集 {r['highlight_offset_acquired_m']*1000:5.1f}mm"
              f" (残差 {r['highlight_offset_discrepancy_m']*1000:5.1f}mm)  "
              f"覆盖度 {r['coverage']:.3f}")
    cov = res["coverage"]
    print(f"  覆盖不足表面点: {cov['n_insufficient']} / "
          f"{cov['n_surface_points']} (索引已单独存库, 未静默丢弃)")
    print("\n-- 图像空间阴影方向 (用于观察翻转现象) --")
    for view, o in res["obs"].items():
        dm = o["model"]["shadow_dir_img"]
        da = o["acquired"]["shadow_dir_img"]
        print(f"  {view:5s} 模型 ({dm[0]:+.3f}, {dm[1]:+.3f})  "
              f"采集 ({da[0]:+.3f}, {da[1]:+.3f})")
    print("\n-- 法向分组—亮度一致性曲线 --")
    for g in res["group_rows"]:
        flag = "  << 偏离偏高" if g["flagged"] else ""
        print(f"  组{g['group_id']} 像素 {g['n_pixels']:6d}  "
              f"实测 {g['measured']:.3f}  解析 {g['analytic']:.3f}  "
              f"偏离 {g['deviation']:.3f} (视角 {g['dev_view']})  "
              f"主贡献视角 {g['top_view']}{flag}")
    print("\n-- 可疑视角清单 --")
    if not res["evidence"]:
        print("  (空: 无视角越限)")
    for ev in res["evidence"]:
        lamps = "; ".join(
            f"灯{e['lamp']} dir={_fmt_vec(e['direction'])} "
            + (f"{e['lux']:.1f}lx" if e["valid"] else f"无效:{e['reason']}")
            for e in ev["lamps"])
        print(f"  视角 {ev['view']}  判据 {ev['criterion']}  "
              f"数值 {ev['value']:.4f} > 阈值 {ev['threshold']}")
        print(f"    涉及表面点索引: {ev['point_indices']}")
        print(f"    该视角灯光: {lamps}")


def cmd_run(args):
    res = run_pipeline(args.plan, artifact=args.artifact, db_path=args.db)
    print_report(res)
    print(f"\n已写入 {args.db} (run_id={res['run_id']})")


def cmd_query(args):
    conn = db.connect(args.db)
    run = db.latest_run(conn, args.artifact, args.plan)
    rid = run["run_id"]
    print(f"== 回查 run_id={rid}  藏品={args.artifact} 方案={args.plan} ==")
    print("输入摘要:", json.dumps(run["input"], ensure_ascii=False))
    for table in ("light_params", "ledger", "attribution", "ref_compare",
                  "truth_check", "suspicious", "normal_groups", "coverage"):
        rows = db.fetch_all(conn, table, rid)
        print(f"\n[{table}] {len(rows)} 行")
        for r in rows:
            print("  ", json.dumps(r, ensure_ascii=False, default=str))
    conn.close()


def cmd_verify(args):
    conn = db.connect(args.db)
    run = db.latest_run(conn, args.artifact, args.plan)
    rid = run["run_id"]
    print(f"核对 run_id={rid} (藏品={args.artifact} 方案={args.plan}) …")
    res = run_pipeline(args.plan, artifact=args.artifact, db_path=args.db,
                       store=False)
    ok = True
    if res["input_hash"] != run["input_hash"]:
        ok = False
        print("  [FAIL] 输入摘要 hash 不一致")
    else:
        print("  [OK] 输入摘要 hash 一致")
    stored_ledger = []
    for r in db.fetch_all(conn, "ledger", rid):
        stored_ledger.append({
            "view": r["view"], "lamp": r["lamp"],
            "direction": [r["dir_x"], r["dir_y"], r["dir_z"]],
            "lux": r["lux"],
            "cct": None if r["cct"] < 0 else r["cct"],
            "n_pixels": r["n_pixels"], "status": r["status"]})
    if ledger_signature(stored_ledger) == ledger_signature(res["ledger"]):
        print(f"  [OK] 光照账目逐项一致 ({len(stored_ledger)} 行)")
    else:
        ok = False
        print("  [FAIL] 光照账目不一致")
    stored_ev = []
    for r in db.fetch_all(conn, "suspicious", rid):
        stored_ev.append({
            "view": r["view"], "criterion": r["criterion"],
            "value": r["value"], "threshold": r["threshold"],
            "point_indices": json.loads(r["point_indices_json"]),
            "lamps": json.loads(r["lamps_json"])})
    sig_db = evidence_signature(stored_ev)
    sig_new = evidence_signature([
        {"view": e["view"], "criterion": e["criterion"],
         "value": e["value"], "threshold": e["threshold"],
         "point_indices": e["point_indices"], "lamps": e["lamps"]}
        for e in res["evidence"]])
    if sig_db == sig_new:
        print(f"  [OK] 可疑视角清单逐项一致 ({len(stored_ev)} 条)")
    else:
        ok = False
        print("  [FAIL] 可疑视角清单不一致")
    stored_pngs = {r["view"]: bytes(r["png"])
                   for r in db.fetch_all(conn, "images", rid)
                   if r["kind"] == "relit"}
    same = (all(stored_pngs.get(v) == p for v, p in res["pngs"].items())
            and len(stored_pngs) == len(res["pngs"]))
    if same:
        print(f"  [OK] 重照明图像重生成逐字节相同 ({len(res['pngs'])} 幅)")
    else:
        ok = False
        print("  [FAIL] 重照明图像重生成不一致")
    conn.close()
    print("验收:", "通过" if ok else "未通过")
    sys.exit(0 if ok else 1)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="relight")
    ap.add_argument("--db", default="relight.db")
    ap.add_argument("--artifact", default="bronze-relief-01")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("run", "query", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--plan", choices=["before", "after"], required=True)
    args = ap.parse_args(argv)
    {"run": cmd_run, "query": cmd_query, "verify": cmd_verify}[args.cmd](args)


if __name__ == "__main__":
    main()
