"""Local offline entry command.

Usage examples (run from the repository root):

    python -m bone_assembly.cli run \
        --fragments-dir data/batches/batch_001 --config configs/default.json \
        --store-dir store --output-dir output

    python -m bone_assembly.cli run --fragments-dir data/batches/batch_002 \
        --check-consistency

    python -m bone_assembly.cli evaluate --truth data/truth/ground_truth.json
    python -m bone_assembly.cli query fragment FEM1
    python -m bone_assembly.cli query layer T3-L2
    python -m bone_assembly.cli query group GRP-FEMUR
    python -m bone_assembly.cli history
    python -m bone_assembly.cli verify
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .config import load_config
from .evaluate import evaluate_against_truth
from .incremental import check_incremental_consistency
from .pipeline import run_batch
from .store import LocalStore
from .util import dump_json


REPO_ROOT = Path(__file__).resolve().parent.parent


def _print_json(obj) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2, default=str))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="bone-assembly",
        description="本机离线骨骼碎片拼接分析内核：候选匹配、断裂边验证、拼接组与复核清单。",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_run = sub.add_parser("run", help="读取碎片目录与配置，运行分析并输出清单/分组/复核")
    p_run.add_argument("--fragments-dir", default=str(REPO_ROOT / "data" / "batches" / "batch_001"))
    p_run.add_argument("--config", default=str(REPO_ROOT / "configs" / "default.json"))
    p_run.add_argument("--store-dir", default=str(REPO_ROOT / "store"))
    p_run.add_argument("--output-dir", default=str(REPO_ROOT / "output"))
    p_run.add_argument("--templates-dir", default=str(REPO_ROOT / "data" / "templates"))
    p_run.add_argument("--mode", choices=["incremental", "full"], default="incremental")
    p_run.add_argument("--check-consistency", action="store_true",
                       help="更新后执行全量重算并核对拼接组一致性")

    p_eval = sub.add_parser("evaluate", help="以人工真值检验排序/负样本剔除/分组/增量一致性")
    p_eval.add_argument("--truth", default=str(REPO_ROOT / "data" / "truth" / "ground_truth.json"))
    p_eval.add_argument("--config", default=str(REPO_ROOT / "configs" / "default.json"))
    p_eval.add_argument("--store-dir", default=str(REPO_ROOT / "store"))
    p_eval.add_argument("--output", default=str(REPO_ROOT / "output" / "acceptance_report.json"))
    p_eval.add_argument("--templates-dir", default=str(REPO_ROOT / "data" / "templates"))
    p_eval.add_argument("--no-consistency", action="store_true")

    p_q = sub.add_parser("query", help="按碎片编号/层位/拼接组检索回看")
    qsub = p_q.add_subparsers(dest="query_kind", required=True)
    qf = qsub.add_parser("fragment")
    qf.add_argument("fragment_id")
    qf.add_argument("--store-dir", default=str(REPO_ROOT / "store"))
    ql = qsub.add_parser("layer")
    ql.add_argument("layer")
    ql.add_argument("--store-dir", default=str(REPO_ROOT / "store"))
    qg = qsub.add_parser("group")
    qg.add_argument("group_id")
    qg.add_argument("--store-dir", default=str(REPO_ROOT / "store"))
    qgs = qsub.add_parser("groups")
    qgs.add_argument("--layer", default=None)
    qgs.add_argument("--store-dir", default=str(REPO_ROOT / "store"))

    p_hist = sub.add_parser("history", help="查看每次更新版本")
    p_hist.add_argument("--store-dir", default=str(REPO_ROOT / "store"))
    p_hist.add_argument("--limit", type=int, default=20)

    p_ver = sub.add_parser("verify", help="对最新运行做增量 vs 全量一致性核对")
    p_ver.add_argument("--config", default=str(REPO_ROOT / "configs" / "default.json"))
    p_ver.add_argument("--store-dir", default=str(REPO_ROOT / "store"))
    p_ver.add_argument("--templates-dir", default=str(REPO_ROOT / "data" / "templates"))
    p_ver.add_argument("--output", default=str(REPO_ROOT / "output" / "consistency_latest.json"))

    return parser


def _cmd_run(args) -> int:
    result = run_batch(
        batch_dir=args.fragments_dir,
        config_path=args.config,
        store_dir=args.store_dir,
        output_dir=args.output_dir,
        templates_dir=args.templates_dir,
        mode=args.mode,
        check_consistency=args.check_consistency,
    )
    report = result["report"]
    print(f"[run] run_id={report['run_id']} mode={report['mode']} batch={report['batch_id']}")
    print(f"[run] 有效碎片 {report['n_candidate_fragments']}，配对分数 {report['n_pair_scores']}，"
          f"验证候选 {report['n_selected_for_validation']}，通过边 {report['n_passed_pairs']}，"
          f"判负 {report['n_failed_validated_pairs']}")
    print(f"[run] 拼接组 {report['n_groups']}，复核碎片 {report['n_review']}，输入错误 {report['n_batch_errors']}")
    for g in report["group_summary"]:
        print(f"  - {g['group_id']} [{g['status']}] {g['part']} "
              f"members={','.join(g['members'])} pairs={g['pair_count']} conf={g['part_confidence']}")
    for r in report["review_summary"]:
        print(f"  ! 复核 {r['fragment_id']} ({r['layer']}): {','.join(r['reasons'])}")
    for e in report["error_summary"]:
        print(f"  x 错误 {e['fragment_id']}: {e['code']} - {e['message']}")
    stats = report["stats"]
    print(f"[run] 增量统计: 新增表征 {stats['new']}，变化重算 {stats['changed']}，"
          f"复用表征 {stats['reused_reps']}，重算配对 {stats['recomputed_pairs']}，"
          f"沿用配对 {stats['carried_pairs']}，重验 {stats['revalidated_pairs']}，"
          f"沿用验证 {stats['carried_verifications']}")
    if result["consistency"] is not None:
        c = result["consistency"]
        if c["consistent"]:
            print("[run] 一致性核对: 增量更新与全量重算拼接组完全一致 ✓")
        else:
            print("[run] 一致性核对: 不一致 ✗")
            print(json.dumps(c["counts"], ensure_ascii=False))
            for f in c["affected_fragments"]:
                print(f"    受影响碎片 {f['fragment_id']}: "
                      f"{f['incremental_group']} -> {f['full_recompute_group']}")
            for p in c["affected_pairs"]:
                print(f"    受影响匹配对 {p['pair_key']} [{p.get('kind', 'diff')}]: "
                      f"inc(pass={p.get('incremental_passed')},"
                      f"sel={p.get('incremental_selected')}) "
                      f"full(pass={p.get('full_recompute_passed')},"
                      f"sel={p.get('full_recompute_selected')})")
    print(f"[run] 产物目录: {result['artifact_dir']}")
    print(f"[run] 最新清单: {Path(args.output_dir) / 'candidates.json'}")
    return 0


def _cmd_evaluate(args) -> int:
    cfg = load_config(args.config)
    store = LocalStore(args.store_dir)
    report = evaluate_against_truth(
        store=store, truth_path=args.truth, cfg=cfg,
        templates_dir=args.templates_dir, output_path=args.output,
        check_consistency=not args.no_consistency,
    )
    for check in report["checks"]:
        mark = "PASS" if check["passed"] else "FAIL"
        print(f"[{mark}] {check['check']}")
        detail = check["detail"]
        if check["check"] == "candidate_ranking":
            print(f"       MRR={detail['mrr']} Hit@1={detail['hit_at_1']} "
                  f"Hit@3={detail['hit_at_3']} Hit@5={detail['hit_at_5']} "
                  f"Hit@{detail['max_allowed_rank']}="
                  f"{detail[f'hit_at_{detail['max_allowed_rank']}']}/{detail['n_true_pairs']}")
            for p in detail["pairs"]:
                if p.get("found"):
                    print(f"       {p['pair']}: best_rank={p['best_rank']} "
                          f"sim={p['fused_similarity']} shape={p['shape_contribution']} "
                          f"tex={p['texture_contribution']}")
        elif check["check"] == "hard_negatives_rejected":
            for r in detail["records"]:
                print(f"       {r['pair']}: rejected={not r['passed']} "
                      f"codes={r['violation_codes']} normalRMSE={r['normal_angle_rmse_deg']} "
                      f"corr={r['curvature_corr']}")
        elif check["check"] == "groups_and_parts":
            print(f"       组精确匹配 {detail['exact_member_set_matches']}/{detail['truth_groups']}, "
                  f"部位正确 {detail['group_part_correct']}, 标签 {detail['fragment_label_accuracy']}, "
                  f"pairwise F1={detail['pairwise_f1']}")
        elif check["check"] == "incremental_equals_full":
            print(f"       consistent counts={detail.get('counts', {})}")
        elif check["check"] == "input_error_codes":
            for r in detail["records"]:
                print(f"       {r['fragment_id']}: expected={r['expected']} "
                      f"actual={r['actual']} ok={r['ok']}")
        elif check["check"] == "texture_confidence_markers":
            for r in detail["records"]:
                print(f"       {r['fragment_id']}: usable={r['actual_usable']} "
                      f"(expected {r['expected_usable']}) conf={r['confidence']} "
                      f"weather={r['weathering']}")
    print(f"[evaluate] 验收结论: {'全部通过 ✓' if report['acceptance_passed'] else '存在失败项 ✗'}")
    print(f"[evaluate] 报告已写入: {args.output}")
    return 0 if report["acceptance_passed"] else 1


def _cmd_query(args) -> int:
    store = LocalStore(args.store_dir)
    if args.query_kind == "fragment":
        detail = store.fragment_detail(args.fragment_id)
        if detail is None:
            print(f"未找到碎片: {args.fragment_id}", file=sys.stderr)
            return 2
        frag = detail["fragment"]
        print(f"碎片 {frag['fragment_id']} | 层位 {frag['layer']} | 状态 {frag['status']} "
              f"| 清洗 {frag['cleaning_state']} | 表征版本 v{frag['rep_version']}")
        if frag["status"] == "error":
            print(f"  业务错误码: {frag['error_code']}")
            print(f"  错误信息: {frag['error_message']}")
        rep = detail["representation"]
        if rep:
            tex = rep.get("texture", {})
            print(f"  纹理可用: {tex.get('usable')} conf={tex.get('confidence')} "
                  f"密度={tex.get('density')} 走向={tex.get('dominant_orientation_deg')}° "
                  f"风化={tex.get('weathering')}")
            print(f"  外轮廓原始顶点={rep['contour']['raw_vertex_count']} "
                  f"周长={rep['contour']['perimeter_px']}px 断裂边数={len(rep.get('edges', []))}")
            qc = rep.get("image_contour_qc", {})
            print(f"  影像轮廓QC: 提取={qc.get('extracted')} 点数={qc.get('point_count')} "
                  f"IoU={qc.get('iou_with_annotation')}")
        if detail["group"]:
            print(f"  所属拼接组: {detail['group']['group_id']} "
                  f"[{detail['group']['status']}] {detail['group']['part_name_zh']}")
        if detail["review"]:
            print(f"  低置信复核: {detail['review']['reasons']}")
        if detail["verification"]:
            v = detail["verification"]
            print(f"  几何验证({v.get('pair_key')}): passed={v.get('pair_passed')} "
                  f"violations={[x.get('code') for x in v.get('violations', [])]}")
        print("  Top 候选:")
        for c in detail["top_candidates"][:8]:
            print(f"    rank=#{c.get('my_rank')} (对方榜内 #{c.get('other_rank')}) {c['fragment_id']} "
                  f"sim={c['fused_similarity']} selected={c['selected_for_validation']}")
        print(f"  表征版本历史: "
              f"{[(h['rep_version'], h['run_id']) for h in detail['representation_history']]}")
    elif args.query_kind == "layer":
        rows = store.fragments_by_layer(args.layer)
        if not rows:
            print(f"未找到层位: {args.layer}", file=sys.stderr)
            return 2
        print(f"层位 {args.layer} 共 {len(rows)} 块碎片:")
        for r in rows:
            print(f"  {r['fragment_id']:12s} status={r['status']:5s} "
                  f"clean={r['cleaning_state'] or '-':8s} v{r['rep_version']} "
                  f"{r['error_code'] or ''}")
        groups = store.groups_for_layer(args.layer)
        print(f"  关联拼接组: {[g['group_id'] for g in groups]}")
    elif args.query_kind == "group":
        groups = store.load_groups()
        g = next((x for x in groups if x["group_id"] == args.group_id), None)
        if g is None:
            print(f"未找到拼接组: {args.group_id}（最新运行 {store.latest_run_id()}）",
                  file=sys.stderr)
            return 2
        _print_json(g)
    elif args.query_kind == "groups":
        groups = store.load_groups()
        if args.layer:
            layer_fids = {r["fragment_id"] for r in store.fragments_by_layer(args.layer)}
            groups = [g for g in groups if set(g["members"]) & layer_fids]
        for g in groups:
            print(f"{g['group_id']:18s} [{g['status']:12s}] "
                  f"{(g.get('part_name_zh') or g.get('part_name') or '-'):8s} "
                  f"members={','.join(g['members'])} evidence_pairs={g['pair_count']} "
                  f"conf={g['part_confidence']}")
    return 0


def _cmd_history(args) -> int:
    store = LocalStore(args.store_dir)
    runs = store.list_runs(limit=args.limit)
    if not runs:
        print("暂无运行记录。")
        return 0
    for r in runs:
        print(f"{r['run_id']}  {r['started_at']}  mode={r['mode']}  status={r['status']}")
        print(f"   batch={r['batch_dir']} parent={r['parent_run_id']}")
        print(f"   条目={r['n_batch_entries']} 新增={r['n_new']} 变化={r['n_changed']} "
              f"复用表征={r['n_reused_reps']} 重算配对={r['n_recomputed_pairs']} "
              f"沿用配对={r['n_carried_pairs']}")
        print(f"   有效碎片={r['n_valid_fragments']} 错误={r['n_error_fragments']} "
              f"组={r['n_groups']} 复核={r['n_review']} cfg={r['config_fingerprint']}")
    return 0


def _cmd_verify(args) -> int:
    cfg = load_config(args.config)
    store = LocalStore(args.store_dir)
    report = check_incremental_consistency(
        store=store, cfg=cfg, templates_dir=args.templates_dir,
        output_dir=Path(args.output).parent,
    )
    dump_json(args.output, report)
    summary = {k: report[k] for k in ("check", "source", "consistent", "counts",
                                       "affected_fragments", "affected_pairs",
                                       "partition_differences")}
    _print_json(summary)
    if report["consistent"]:
        print("[verify] 一致 ✓")
        return 0
    print("[verify] 不一致 ✗，详见 " + args.output)
    return 2


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    handlers = {
        "run": _cmd_run,
        "evaluate": _cmd_evaluate,
        "query": _cmd_query,
        "history": _cmd_history,
        "verify": _cmd_verify,
    }
    return handlers[args.command](args)


if __name__ == "__main__":
    raise SystemExit(main())
