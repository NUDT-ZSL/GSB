"""Command-line entrypoint for the offline DNS domain-adaptation pipeline.

Subcommands:
  generate   - fixed-seed synthetic query log + labels
  prepare    - parse/filter/features/vocabulary/window-ready arrays
  train      - train one experiment (auto-resumes from its checkpoint)
  train-all  - train every experiment defined in the config
  score      - perplexity candidate list for one experiment
  report     - aggregate metrics and the comparison report
  run-all    - full pipeline end to end
  verify     - rerun and assert reproducibility / anomaly separation
"""

from __future__ import annotations

import argparse
import json
import os
import sys

from dns_adapt.config import load_config, resolve_paths
from dns_adapt.data_pipeline import read_labels
from dns_adapt.errors import PipelineError
from dns_adapt.generator import generate
from dns_adapt.data_pipeline import load_prepared, prepare
from dns_adapt.metrics import rank_volatility, summarize
from dns_adapt.reporting import (build_report, write_loss_curves, write_report,
                                 write_summary_json)
from dns_adapt.scoring import score_domains, write_candidates
from dns_adapt.trainer import train
from dns_adapt.window_manifest import write_window_manifests


def _cfg(args):
    return resolve_paths(load_config(args.config), args.config)


def cmd_generate(args):
    cfg = _cfg(args)
    info = generate(cfg)
    print(json.dumps(info, indent=2, ensure_ascii=False))
    return 0


def cmd_prepare(args):
    cfg = _cfg(args)
    report = prepare(cfg)
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0


def _find_experiment(cfg, name):
    for experiment in cfg["experiments"]:
        if experiment["name"] == name:
            return experiment
    raise PipelineError(11, f"unknown experiment: {name}")


def cmd_train(args):
    cfg = _cfg(args)
    experiment = _find_experiment(cfg, args.experiment)
    prepared = load_prepared(cfg["paths"]["prepared"])
    result = train(cfg, experiment, prepared, resume=not args.fresh)
    print(json.dumps({"experiment": result["name"],
                      "final_val_loss": result["final_val_loss"],
                      "checkpoint": result["checkpoint"]}, indent=2))
    return 0


def cmd_train_all(args):
    cfg = _cfg(args)
    prepared = load_prepared(cfg["paths"]["prepared"])
    results = []
    for experiment in cfg["experiments"]:
        result = train(cfg, experiment, prepared, resume=not args.fresh)
        results.append(result)
        print(f"[train] {result['name']}: val_loss={result['final_val_loss']:.6f}")
    write_loss_curves(cfg["paths"]["metric_dir"], results)
    return 0


def _score_all(cfg, prepared):
    labels = read_labels(cfg["paths"]["labels"])
    per_experiment_rows, score_summary = {}, {}
    for experiment in cfg["experiments"]:
        rows = score_domains(cfg, experiment, prepared, prepared["eval"], labels)
        per_experiment_rows[experiment["name"]] = rows
        score_summary[experiment["name"]] = summarize(rows)
        candidate_path = os.path.join(cfg["paths"]["metric_dir"],
                                      f"candidates_{experiment['name']}.csv")
        write_candidates(candidate_path, rows)
    return per_experiment_rows, score_summary


def train_final(train_results, name):
    for result in train_results:
        if result["name"] == name:
            return result["final_val_loss"]
    return float("inf")


def _recommend(cfg, train_results, score_summary):
    def key(name):
        return (score_summary[name]["auc"], -train_final(train_results, name))
    return max(score_summary, key=key)


def _gap_notes(recommended, train_results, score_summary):
    rec = next(r for r in train_results if r["name"] == recommended)
    lines = [f"- 推荐 `{recommended}`：窗口={rec['window']}，步长 k={rec['k_list']}，"
             f"最终验证损失={rec['final_val_loss']:.6f}，"
             f"AUC={score_summary[recommended]['auc']:.4f}，"
             f"KS={score_summary[recommended]['ks']:.4f}。"]
    for result in train_results:
        if result["name"] == recommended:
            continue
        delta = result["final_val_loss"] - rec["final_val_loss"]
        auc_delta = score_summary[recommended]["auc"] - score_summary[result["name"]]["auc"]
        lines.append(
            f"- 对比 `{result['name']}`：验证损失差 {delta:+.6f}，AUC 差 {auc_delta:+.4f}；"
            "窗口/步长差异改变了每个 token 可利用的上文长度与预测距离，"
            "随机拼接域名缺少可复用的局部 n-gram 模式，损失上升更明显，从而拉大两类困惑度差距。")
    return "\n".join(lines)


def cmd_score(args):
    cfg = _cfg(args)
    prepared = load_prepared(cfg["paths"]["prepared"])
    labels = read_labels(cfg["paths"]["labels"])
    if args.experiment:
        experiment = _find_experiment(cfg, args.experiment)
        rows = score_domains(cfg, experiment, prepared, prepared["eval"], labels)
        path = os.path.join(cfg["paths"]["metric_dir"], f"candidates_{experiment['name']}.csv")
        write_candidates(path, rows)
        print(f"wrote {path} ({len(rows)} candidates)")
        return 0
    _per_experiment_rows, score_summary = _score_all(cfg, prepared)
    print(json.dumps(score_summary, indent=2, ensure_ascii=False))
    return 0


def cmd_report(args):
    cfg = _cfg(args)
    prepared = load_prepared(cfg["paths"]["prepared"])
    train_results = [train(cfg, exp, prepared, resume=True) for exp in cfg["experiments"]]
    write_loss_curves(cfg["paths"]["metric_dir"], train_results)
    per_experiment_rows, score_summary = _score_all(cfg, prepared)
    volatility = rank_volatility(per_experiment_rows)
    recommended = _recommend(cfg, train_results, score_summary)
    content = build_report(cfg, train_results, score_summary, volatility,
                           recommended, _gap_notes(recommended, train_results, score_summary))
    report_path = os.path.join(cfg["paths"]["report_dir"], "comparison_report.md")
    write_report(report_path, content)
    write_summary_json(os.path.join(cfg["paths"]["metric_dir"], "score_summary.json"),
                       {"recommended": recommended, "summary": score_summary,
                        "volatility": volatility})
    print(f"wrote {report_path}")
    return 0


def cmd_run_all(args):
    cfg = _cfg(args)
    print("[1/5] generate")
    generate(cfg)
    print("[2/5] prepare")
    drop = prepare(cfg)
    print(json.dumps(drop, indent=2, ensure_ascii=False))
    prepared = load_prepared(cfg["paths"]["prepared"])
    write_window_manifests(cfg, prepared)
    print("[3/5] train all")
    train_results = [train(cfg, exp, prepared, resume=not args.fresh) for exp in cfg["experiments"]]
    write_loss_curves(cfg["paths"]["metric_dir"], train_results)
    for result in train_results:
        print(f"  {result['name']}: {result['final_val_loss']:.6f}")
    print("[4/5] score")
    per_experiment_rows, score_summary = _score_all(cfg, prepared)
    volatility = rank_volatility(per_experiment_rows)
    print("[5/5] report")
    recommended = _recommend(cfg, train_results, score_summary)
    content = build_report(cfg, train_results, score_summary, volatility,
                           recommended, _gap_notes(recommended, train_results, score_summary))
    write_report(os.path.join(cfg["paths"]["report_dir"], "comparison_report.md"), content)
    write_summary_json(os.path.join(cfg["paths"]["metric_dir"], "score_summary.json"),
                       {"recommended": recommended, "summary": score_summary,
                        "volatility": volatility})
    print(f"recommended configuration: {recommended}")
    return 0


def cmd_verify(args):
    from dns_adapt.verify import run_verification
    cfg = _cfg(args)
    return run_verification(cfg, args)


def build_parser():
    parser = argparse.ArgumentParser(description="offline DNS domain adaptation pipeline")
    parser.add_argument("--config", default="configs/config.json")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("generate").set_defaults(func=cmd_generate)
    sub.add_parser("prepare").set_defaults(func=cmd_prepare)
    p_train = sub.add_parser("train")
    p_train.add_argument("experiment")
    p_train.add_argument("--fresh", action="store_true")
    p_train.set_defaults(func=cmd_train)
    p_all = sub.add_parser("train-all")
    p_all.add_argument("--fresh", action="store_true")
    p_all.set_defaults(func=cmd_train_all)
    p_score = sub.add_parser("score")
    p_score.add_argument("experiment", nargs="?", default=None)
    p_score.set_defaults(func=cmd_score)
    sub.add_parser("report").set_defaults(func=cmd_report)
    p_run = sub.add_parser("run-all")
    p_run.add_argument("--fresh", action="store_true")
    p_run.set_defaults(func=cmd_run_all)
    p_verify = sub.add_parser("verify")
    p_verify.add_argument("--tolerance", type=float, default=1e-8)
    p_verify.set_defaults(func=cmd_verify)
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except PipelineError as exc:
        print(f"[error code {exc.code}] {exc}", file=sys.stderr)
        return exc.code


if __name__ == "__main__":
    raise SystemExit(main())

