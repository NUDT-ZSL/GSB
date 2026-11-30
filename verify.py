#!/usr/bin/env python3
"""验收脚本：固定种子下核对对齐计数、损失有限且下降、增益/遗忘可复算、续训一致。

用法: python3 verify.py [工作目录]   （默认 verify_ws/）
"""

import json
import math
import os
import shutil
import sys
from fractions import Fraction

import numpy as np

from petkd import workspace
from petkd.alignment import align_teacher_distribution, load_mapping
from petkd.distill import kl_loss_and_grad, soften_teacher
from petkd.errors import (BizError, E_CKPT_VERSION, E_INDEX_RANGE,
                          E_RATIO_INVALID, E_TEMP_INVALID)
from petkd.models import load_model, logits_all, logits_for
from petkd.trainer import (CHECKPOINT_VERSION, TrainConfig, domain_count_at_step,
                           load_checkpoint)

CHECKS = []


def check(name):
    def deco(fn):
        CHECKS.append((name, fn))
        return fn
    return deco


ROOT = sys.argv[1] if len(sys.argv) > 1 else "verify_ws"
SEED = 42


@check("词表对齐计数与概率质量记录")
def _(ctx):
    mapping = load_mapping(workspace.paths(ROOT)["vocab_map"])
    c = mapping["counts"]
    assert c["shared"] == 20, c
    assert c["special"] == 4, c
    assert c["student_only"] == 8, c
    assert c["teacher_only"] == 6, c
    # 教师独有词不得映射到学生特殊符号
    for tid_str, sid in mapping["teacher_to_student"].items():
        if sid is not None:
            continue
        assert sid is None
    teacher_only_ids = {e["teacher_id"] for e in mapping["teacher_only"]}
    special_student_ids = {e["student_id"] for e in mapping["special"]}
    for tid in teacher_only_ids:
        sid = mapping["teacher_to_student"][str(tid)]
        assert sid is None or sid not in special_student_ids
    # 对齐后分布归一 + 裁剪/重归一质量计量
    teacher = load_model(workspace.paths(ROOT)["teacher"])
    probs = soften_teacher(logits_all(teacher)[0], 2.0)
    aligned, stats = align_teacher_distribution(probs, mapping)
    assert abs(aligned.sum() - 1.0) < 1e-12
    assert stats["trimmed_mass"] > 0.0
    assert abs(stats["renorm_mass"] - (1.0 - stats["trimmed_mass"])) < 1e-12
    report = ctx["alignment_report"]
    pos = report["positions"]
    assert pos["aligned"] + pos["student_only_no_target"] == pos["total"]
    assert pos["student_only_no_target"] > 0
    return f"shared={c['shared']} special={c['special']} student_only={c['student_only']} " \
           f"teacher_only={c['teacher_only']} trimmed_mean=" \
           f"{report['probability_mass']['trimmed_mean_per_aligned_position']:.6f}"


@check("低温度极端峰值下蒸馏损失有限")
def _(ctx):
    teacher = load_model(workspace.paths(ROOT)["teacher"])
    student = load_model(workspace.paths(ROOT)["student_init"])
    mapping = load_mapping(workspace.paths(ROOT)["vocab_map"])
    t_logits = logits_all(teacher)
    s_logits = logits_all(student)
    for temp in (1e-3, 1e-2, 0.1):
        for row in range(t_logits.shape[0]):
            tp = soften_teacher(t_logits[row], temp)
            aligned, _ = align_teacher_distribution(tp, mapping)
            if not np.any(aligned):
                continue
            loss, grad = kl_loss_and_grad(s_logits[row], aligned, temp)
            assert math.isfinite(loss), f"T={temp} row={row} loss={loss}"
            assert np.all(np.isfinite(grad)), f"T={temp} row={row} 梯度非有限"
    return "T∈{1e-3,1e-2,0.1} 全部行损失与梯度有限"


@check("蒸馏损失有限且逐轮下降")
def _(ctx):
    log = ctx["log_main"]
    losses = [s["loss"] for s in log["steps"]]
    assert all(l is not None and math.isfinite(l) for l in losses)
    epoch_means = [e["loss_mean"] for e in log["epochs"]]
    assert epoch_means[-1] < epoch_means[0], epoch_means
    return f"轮损失 {['%.4f' % m for m in epoch_means]}"


@check("配比的步级精确落位与可复现余数规则")
def _(ctx):
    log = ctx["log_main"]
    cfg = log["config"]
    b, r = cfg["batch_size"], cfg["ratio"]
    for s in log["steps"]:
        assert s["n_domain"] + s["n_general"] == b
        assert s["n_domain"] == domain_count_at_step(s["global_step"], b, r)
        assert abs(s["actual_ratio"] - s["n_domain"] / b) < 1e-12
    total_dom = sum(s["n_domain"] for s in log["steps"])
    expect = int(Fraction(str(r)) * b * len(log["steps"]))
    assert total_dom == expect, (total_dom, expect)
    return f"批大小 {b}，配比 {r}，{len(log['steps'])} 步领域样本合计 {total_dom}=={expect}"


@check("中断续训与不间断训练逐轮损失一致")
def _(ctx):
    full = ctx["log_full"]
    resumed = ctx["log_resumed"]
    full_losses = [e["loss_mean"] for e in full["epochs"]]
    resumed_losses = [e["loss_mean"] for e in resumed["epochs"]]
    assert len(full_losses) == len(resumed_losses)
    for a, b in zip(full_losses, resumed_losses):
        assert a == b, (full_losses, resumed_losses)
    full_steps = [s["loss"] for s in full["steps"]]
    resumed_steps = [s["loss"] for s in resumed["steps"]]
    assert full_steps == resumed_steps
    return f"{len(full_losses)} 轮损失序列完全一致"


@check("检查点版本识别（旧格式拒绝加载）")
def _(ctx):
    run_dir = os.path.join(workspace.paths(ROOT)["runs"], "verify_full")
    ckpt_dir = os.path.join(run_dir, "checkpoints")
    metas = sorted(f for f in os.listdir(ckpt_dir) if f.endswith(".json"))
    saved = {}
    for name in metas:
        with open(os.path.join(ckpt_dir, name), "r", encoding="utf-8") as f:
            saved[name] = json.load(f)
        assert saved[name]["checkpoint_version"] == CHECKPOINT_VERSION
    for name in metas:
        tampered = dict(saved[name], checkpoint_version=CHECKPOINT_VERSION - 1)
        with open(os.path.join(ckpt_dir, name), "w", encoding="utf-8") as f:
            json.dump(tampered, f)
    try:
        load_checkpoint(run_dir)
        raise AssertionError("旧版本检查点未被拒绝")
    except BizError as exc:
        assert exc.code == E_CKPT_VERSION, exc.code
    finally:
        for name in metas:
            with open(os.path.join(ckpt_dir, name), "w", encoding="utf-8") as f:
                json.dump(saved[name], f)
    return f"版本 {CHECKPOINT_VERSION - 1} 被拒绝并返回 {E_CKPT_VERSION}"


@check("领域增益与通用遗忘可复算")
def _(ctx):
    ev = ctx["eval_main"]
    gain = ev["domain_loss_before"] - ev["domain_loss_after"]
    forget = ev["general_loss_after"] - ev["general_loss_before"]
    assert abs(gain - ev["domain_adaptation_gain"]) < 1e-12
    assert abs(forget - ev["general_forgetting"]) < 1e-12
    assert gain > 0.0, f"领域增益应大于 0，实际 {gain}"
    return f"领域增益 {gain:.6f}，通用遗忘 {forget:.6f}"


@check("评估样本与训练样本互斥")
def _(ctx):
    corpus = ctx["corpus"]
    train = {tuple(s) for s in corpus["domain_train"] + corpus["general_train"]}
    hold = {tuple(s) for s in corpus["domain_holdout"] + corpus["general_holdout"]}
    assert not (train & hold)
    return f"训练 {len(train)} 条 / 留出 {len(hold)} 条，交集为空"


@check("非法参数返回明确业务错误码")
def _(ctx):
    got = {}
    try:
        soften_teacher(np.zeros(3), 0.0)
    except BizError as exc:
        got["zero_temperature"] = exc.code
    try:
        TrainConfig(run_id="x", ratio=-0.5).validate()
    except BizError as exc:
        got["negative_ratio"] = exc.code
    try:
        student = load_model(workspace.paths(ROOT)["student_init"])
        logits_for(student, [10 ** 6])
    except BizError as exc:
        got["index_out_of_range"] = exc.code
    assert got.get("zero_temperature") == E_TEMP_INVALID, got
    assert got.get("negative_ratio") == E_RATIO_INVALID, got
    assert got.get("index_out_of_range") == E_INDEX_RANGE, got
    return f"{E_TEMP_INVALID} / {E_RATIO_INVALID} / {E_INDEX_RANGE} 均正确返回"


@check("同种子重复执行统计一致")
def _(ctx):
    a = ctx["log_main"]
    b = ctx["log_repeat"]
    assert [s["loss"] for s in a["steps"]] == [s["loss"] for s in b["steps"]]
    assert [s["n_domain"] for s in a["steps"]] == [s["n_domain"] for s in b["steps"]]
    ea, eb = ctx["eval_main"], ctx["eval_repeat"]
    for k in ("domain_adaptation_gain", "general_forgetting"):
        assert ea[k] == eb[k], k
    return "两次运行逐 step 损失、步级构成与评估指标完全一致"


def main():
    if os.path.exists(ROOT):
        shutil.rmtree(ROOT)
    os.makedirs(ROOT)

    ctx = {}
    workspace.setup(ROOT, seed=SEED)
    ctx["alignment_report"] = workspace.align(ROOT, temperature=2.0)["report"]

    import petkd.corpus as corpus_mod
    ctx["corpus"] = corpus_mod.load_corpus(workspace.paths(ROOT)["corpus"])

    base = dict(seed=SEED, temperatures=[2.0], ratio=0.6, batch_size=16,
                epochs=3, lr=3.0, max_grad_norm=5.0)
    ctx["log_main"] = workspace.run_train(ROOT, TrainConfig(run_id="verify_main", **base))
    ctx["log_repeat"] = workspace.run_train(ROOT, TrainConfig(run_id="verify_repeat", **base))
    ctx["log_full"] = workspace.run_train(ROOT, TrainConfig(run_id="verify_full", **base))

    part = dict(base, epochs=1)
    workspace.run_train(ROOT, TrainConfig(run_id="verify_part", **part))
    ctx["log_resumed"] = workspace.run_train(
        ROOT, TrainConfig(run_id="verify_part"), resume=True, target_epochs=3)

    ctx["eval_main"] = workspace.run_evaluate(ROOT, "verify_main")
    ctx["eval_repeat"] = workspace.run_evaluate(ROOT, "verify_repeat")
    workspace.run_evaluate(ROOT, "verify_full")
    workspace.run_report(ROOT)

    failed = 0
    for name, fn in CHECKS:
        try:
            detail = fn(ctx)
            print(f"PASS  {name}  --  {detail}")
        except Exception as exc:  # noqa: BLE001
            failed += 1
            print(f"FAIL  {name}  --  {type(exc).__name__}: {exc}")
    print(f"\n{len(CHECKS) - failed}/{len(CHECKS)} 项通过"
          + ("，全部验收通过" if failed == 0 else f"，{failed} 项未通过"))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
