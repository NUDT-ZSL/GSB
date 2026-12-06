"""训练入口：样本生成、梯度累积训练、参考运行与等价性比对。"""

import argparse
import sys
import tempfile
from pathlib import Path

import numpy as np

from welding_sft import model, samples
from welding_sft.common import (DATA_DIR, E_GRAD, OUTPUT_DIR, load_corpus,
                                load_schedule, read_json, write_json)
from welding_sft.engine import run_training
from welding_sft.report import compare_runs


def cmd_prepare_data(schedule):
    """生成基础模型权重快照（冻结的基础语言模型）。"""
    corpus = load_corpus()
    vocab = samples.build_vocab(corpus)
    mcfg = schedule["model"]
    params = model.init_params(len(vocab), schedule["block_size"],
                               mcfg["d_model"], mcfg["d_hidden"], schedule["seed"])
    path = DATA_DIR / "base_model_snapshot.npz"
    model.save_snapshot(path, params, meta={
        "seed": schedule["seed"], "vocab_size": len(vocab),
        "block_size": schedule["block_size"], **mcfg,
    })
    print(f"基础模型快照已生成: {path} (vocab={len(vocab)})")


def cmd_build_samples(schedule):
    """构造样本块，落盘批次顺序文件与初始化快照（业务要求 1、8）。"""
    corpus = load_corpus()
    vocab = samples.build_vocab(corpus)
    blocks = samples.build_blocks(corpus, vocab, schedule["block_size"])
    order = samples.make_batch_order(
        len(blocks), schedule["micro_batch_size"], schedule["accum_steps"],
        schedule["num_epochs"], schedule["seed"])

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    write_json(OUTPUT_DIR / "vocab.json", vocab)
    samples.save_blocks(OUTPUT_DIR / "blocks.json", blocks)
    write_json(OUTPUT_DIR / "batch_order.json", order)
    params, _ = model.load_snapshot(DATA_DIR / "base_model_snapshot.npz")
    model.save_snapshot(OUTPUT_DIR / "init_snapshot.npz", params,
                        meta={"source": "data/base_model_snapshot.npz",
                              "seed": schedule["seed"]})

    n_long = sum(1 for b in blocks if b["num_chunks"] > 1)
    print(f"样本块: {len(blocks)} (其中超长样本分块 {n_long} 个), "
          f"微批次: {order['n_micro_batches']}, 更新次数: {order['n_updates']}")
    _check_label_boundaries(blocks)


def _check_label_boundaries(blocks):
    """校验：标签不跨样本边界，末位之后全部为忽略索引。"""
    from welding_sft.common import IGNORE_INDEX
    for b in blocks:
        length = b["true_length"]
        for i in range(length - 1):
            assert b["labels"][i] == b["input_ids"][i + 1], b["block_id"]
        for i in range(length - 1, len(b["labels"])):
            assert b["labels"][i] == IGNORE_INDEX, b["block_id"]
    print("标签边界校验通过：无跨样本标签，末位之后均为忽略索引。")


def cmd_train(schedule, mode, out_dir=None, fault_inject=None):
    out_dir = Path(out_dir) if out_dir else OUTPUT_DIR / f"run_{mode}"
    result = run_training(mode, schedule, out_dir, fault_inject=fault_inject)
    if result["code"] == E_GRAD:
        print(f"E_GRAD: 参数 {result['param']} 在更新步 "
              f"{result['update_step']} 出现非有限梯度，未写入半更新状态。")
        return result
    print(f"[{mode}] 更新 {result['n_updates']} 步, "
          f"最终累积损失 {result['final_loss']:.6f} -> {out_dir}")
    return result


def cmd_compare(schedule):
    report = compare_runs(OUTPUT_DIR / "run_accum", OUTPUT_DIR / "run_reference",
                          schedule)
    acc = report["accounting"]
    print(f"更新次数: accum={acc['accum_updates']} "
          f"reference={acc['reference_updates']} 期望={acc['expected_updates']}")
    for step in report["per_update"]:
        print(f"  更新步 {step['update_step']}: "
              f"参数最大绝对差={step['max_param_abs_diff']:.3e} "
              f"损失差={step['loss_diff']:.3e} "
              f"容差内={step['within_tolerance']}")
    print(report["conclusion"])
    return report


def cmd_selftest(schedule):
    """自检：确定性重跑一致、尾批次账目正确、E_GRAD 路径安全。"""
    ok = True
    with tempfile.TemporaryDirectory() as tmp:
        r1 = run_training("accum", schedule, Path(tmp) / "r1")
        r2 = run_training("accum", schedule, Path(tmp) / "r2")
        same_ledger = (read_json(Path(tmp) / "r1/ledger.json")
                       == read_json(Path(tmp) / "r2/ledger.json"))
        t1 = np.load(Path(tmp) / "r1/param_trajectory.npz")
        t2 = np.load(Path(tmp) / "r2/param_trajectory.npz")
        same_traj = all(np.array_equal(t1[k], t2[k]) for k in t1.files)
        print(f"[selftest] 确定性重跑: 账目一致={same_ledger} "
              f"参数轨迹一致={same_traj}")
        ok &= same_ledger and same_traj and r1["code"] == r2["code"] == 0

        order = read_json(OUTPUT_DIR / "batch_order.json")
        n_micro, accum = order["n_micro_batches"], order["accum_steps"]
        ledger = read_json(Path(tmp) / "r1/ledger.json")["entries"]
        tail = ledger[-1]
        expect_tail = n_micro % accum or accum
        tail_ok = (len(ledger) == -(-n_micro // accum)
                   and tail["n_micro_actual"] == expect_tail
                   and tail["n_micro_padded"] == accum - expect_tail
                   and sum(e["n_samples"] for e in ledger)
                   == order["n_blocks"] * order["num_epochs"])
        print(f"[selftest] 尾批次: 微批次 {n_micro} 累积 {accum} -> "
              f"更新 {len(ledger)} 次, 尾窗口实际微批次 "
              f"{tail['n_micro_actual']} 补空 {tail['n_micro_padded']}, "
              f"账目一致={tail_ok}")
        ok &= tail_ok

        def inject_nan(step, grads):
            if step == 1:
                grads["w1"][0, 0] = np.nan
            return grads

        res = run_training("accum", schedule, Path(tmp) / "r3",
                           fault_inject=inject_nan)
        egrad_ok = (res["code"] == E_GRAD and res["param"] == "w1"
                    and res["update_step"] == 1
                    and not (Path(tmp) / "r3/param_trajectory.npz").exists())
        print(f"[selftest] E_GRAD: 返回码={res['code']} 参数={res.get('param')} "
              f"更新步={res.get('update_step')} 无半更新落盘={egrad_ok}")
        ok &= egrad_ok

    print(f"[selftest] 总体: {'通过' if ok else '失败'}")
    return ok


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["prepare-data", "build-samples", "train",
                                            "compare", "all", "selftest"])
    parser.add_argument("--mode", choices=["accum", "reference"], default="accum")
    args = parser.parse_args(argv)

    schedule = load_schedule()
    if args.command in ("prepare-data", "all"):
        cmd_prepare_data(schedule)
    if args.command in ("build-samples", "all"):
        cmd_build_samples(schedule)
    if args.command == "train":
        return cmd_train(schedule, args.mode)["code"]
    if args.command == "all":
        cmd_train(schedule, "accum")
        cmd_train(schedule, "reference")
        report = cmd_compare(schedule)
        return 0 if report["equivalent"] else 1
    if args.command == "compare":
        return 0 if cmd_compare(schedule)["equivalent"] else 1
    if args.command == "selftest":
        return 0 if cmd_selftest(schedule) else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
