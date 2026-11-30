"""工作区编排：资源生成、词表对齐、训练、评估、报告的高层步骤函数。"""

import json
import os

from . import alignment, corpus as corpus_mod, evaluate as evaluate_mod, models, report, vocab as vocab_mod
from .errors import BizError, E_STATE
from .trainer import TrainConfig, train

DEFAULT_SEED = 42
DATA_DIR = "data"
RUNS_DIR = "runs"
PRETRAIN_RUN_ID = "pretrain_general"
PRETRAIN_EPOCHS = 25


def paths(root: str) -> dict:
    return {
        "vocabs": os.path.join(root, DATA_DIR, "vocabs.json"),
        "corpus": os.path.join(root, DATA_DIR, "corpus.json"),
        "teacher": os.path.join(root, DATA_DIR, "teacher.npz"),
        "student_init": os.path.join(root, DATA_DIR, "student_init.npz"),
        "vocab_map": os.path.join(root, RUNS_DIR, "vocab_map.json"),
        "alignment_report": os.path.join(root, RUNS_DIR, "alignment_report.json"),
        "runs": os.path.join(root, RUNS_DIR),
        "eval_report": os.path.join(root, RUNS_DIR, "eval_report.json"),
        "summary": os.path.join(root, RUNS_DIR, "summary.md"),
    }


def _require(path: str, hint: str) -> None:
    if not os.path.exists(path):
        raise BizError(E_STATE, f"缺少 {path}，请先执行 {hint}")


def setup(root: str, seed: int = DEFAULT_SEED,
          pretrain_epochs: int = PRETRAIN_EPOCHS) -> dict:
    """生成词表、教师/学生模型（含逐词 logits）与合成语料。

    学生模型先在通用语料上做确定性蒸馏预训练，模拟"通用语料训练出的模型"，
    预训练结果作为 student_init 保存，其本身也作为一次训练运行留痕。
    """
    p = paths(root)
    vocabs = vocab_mod.build_vocabs(seed)
    vocab_mod.save_vocabs(vocabs, p["vocabs"])

    teacher = models.make_teacher(seed, len(vocabs["teacher"]["tokens"]))
    student_random = models.make_student(seed, len(vocabs["student"]["tokens"]))
    models.save_model(teacher, p["teacher"])

    corpus = corpus_mod.build_corpus(
        seed, vocabs["student"]["tokens"],
        vocabs["meta"]["domain_tokens"], vocabs["meta"]["general_tokens"])
    corpus_mod.save_corpus(corpus, p["corpus"])

    mapping = alignment.build_mapping(
        vocabs["teacher"]["tokens"], vocabs["student"]["tokens"], seed)

    pretrain_cfg = TrainConfig(
        run_id=PRETRAIN_RUN_ID, seed=seed, temperatures=[1.0], ratio=0.0,
        batch_size=16, epochs=pretrain_epochs, lr=5.0, max_grad_norm=5.0)
    pretrain_dir = os.path.join(p["runs"], PRETRAIN_RUN_ID)
    pretrain_log = train(pretrain_cfg, pretrain_dir, vocabs, mapping, corpus,
                         teacher, student_random)
    pretrained = models.load_model(os.path.join(pretrain_dir, "student_final.npz"))
    models.save_model(pretrained, p["student_init"])

    return {
        "teacher_vocab": len(vocabs["teacher"]["tokens"]),
        "student_vocab": len(vocabs["student"]["tokens"]),
        "hidden_dim": teacher["hidden_dim"],
        "pretrain_epochs": pretrain_epochs,
        "pretrain_final_loss": pretrain_log["epochs"][-1]["loss_mean"],
        "n_domain_train": len(corpus["domain_train"]),
        "n_general_train": len(corpus["general_train"]),
        "n_domain_holdout": len(corpus["domain_holdout"]),
        "n_general_holdout": len(corpus["general_holdout"]),
    }


def align(root: str, temperature: float = 2.0) -> dict:
    """执行词表对齐，生成映射文件与对齐报告。"""
    p = paths(root)
    _require(p["vocabs"], "setup（生成资源）")
    _require(p["corpus"], "setup（生成资源）")
    _require(p["teacher"], "setup（生成资源）")

    vocabs = vocab_mod.load_vocabs(p["vocabs"])
    corpus = corpus_mod.load_corpus(p["corpus"])
    teacher = models.load_model(p["teacher"])

    mapping = alignment.build_mapping(
        vocabs["teacher"]["tokens"], vocabs["student"]["tokens"],
        vocabs["meta"]["seed"])
    alignment.save_mapping(mapping, p["vocab_map"])

    report_data = alignment.build_alignment_report(
        corpus, models.logits_all(teacher), mapping, temperature)
    alignment.save_mapping(report_data, p["alignment_report"])
    return {"mapping": mapping, "report": report_data}


def run_train(root: str, config: TrainConfig, resume: bool = False,
              target_epochs: int = None) -> dict:
    p = paths(root)
    for key, hint in ((p["vocabs"], "setup"), (p["corpus"], "setup"),
                      (p["teacher"], "setup"), (p["student_init"], "setup"),
                      (p["vocab_map"], "align（词表对齐）")):
        _require(key, hint)

    vocabs = vocab_mod.load_vocabs(p["vocabs"])
    corpus = corpus_mod.load_corpus(p["corpus"])
    teacher = models.load_model(p["teacher"])
    student_init = models.load_model(p["student_init"])
    mapping = alignment.load_mapping(p["vocab_map"])

    run_dir = os.path.join(p["runs"], config.run_id)
    return train(config, run_dir, vocabs, mapping, corpus, teacher, student_init,
                 resume=resume, target_epochs=target_epochs)


def run_evaluate(root: str, run_id: str) -> dict:
    p = paths(root)
    for key, hint in ((p["corpus"], "setup"), (p["teacher"], "setup"),
                      (p["student_init"], "setup"), (p["vocab_map"], "align")):
        _require(key, hint)

    run_dir = os.path.join(p["runs"], run_id)
    final_path = os.path.join(run_dir, "student_final.npz")
    log_path = os.path.join(run_dir, "train_log.json")
    _require(final_path, f"train（先完成运行 {run_id} 的训练）")

    with open(log_path, "r", encoding="utf-8") as f:
        log = json.load(f)
    temperature = float(log["config"]["temperatures"][-1])

    corpus = corpus_mod.load_corpus(p["corpus"])
    teacher = models.load_model(p["teacher"])
    student_before = models.load_model(p["student_init"])
    student_after = models.load_model(final_path)
    mapping = alignment.load_mapping(p["vocab_map"])

    result = evaluate_mod.evaluate_run(
        student_before, student_after, teacher, mapping, corpus, temperature)
    result["run_id"] = run_id
    result["ratio"] = log["config"]["ratio"]
    evaluate_mod.save_eval(result, os.path.join(run_dir, "eval.json"))
    return result


def collect_runs(root: str) -> list:
    p = paths(root)
    summaries = []
    if not os.path.isdir(p["runs"]):
        return summaries
    for run_id in sorted(os.listdir(p["runs"])):
        run_dir = os.path.join(p["runs"], run_id)
        log_path = os.path.join(run_dir, "train_log.json")
        if not os.path.isfile(log_path):
            continue
        with open(log_path, "r", encoding="utf-8") as f:
            log = json.load(f)
        epochs = [e for e in log["epochs"] if e["loss_mean"] is not None]
        item = {
            "run_id": run_id,
            "temperatures": log["config"]["temperatures"],
            "ratio": log["config"]["ratio"],
            "epochs": len(epochs),
            "first_epoch_loss": epochs[0]["loss_mean"] if epochs else None,
            "last_epoch_loss": epochs[-1]["loss_mean"] if epochs else None,
        }
        eval_path = os.path.join(run_dir, "eval.json")
        if os.path.isfile(eval_path):
            with open(eval_path, "r", encoding="utf-8") as f:
                item["eval"] = json.load(f)
        summaries.append(item)
    return summaries


def run_report(root: str) -> str:
    p = paths(root)
    _require(p["vocab_map"], "align（词表对齐）")
    mapping = alignment.load_mapping(p["vocab_map"])
    alignment_report = None
    if os.path.exists(p["alignment_report"]):
        with open(p["alignment_report"], "r", encoding="utf-8") as f:
            alignment_report = json.load(f)

    run_summaries = collect_runs(root)
    run_evals = [
        {"run_id": rs["run_id"], "temperature": rs["eval"]["temperature"],
         "ratio": rs["ratio"], "eval": rs["eval"]}
        for rs in run_summaries if rs.get("eval")
    ]
    comparison = evaluate_mod.build_comparison_table(run_evals)
    with open(p["eval_report"], "w", encoding="utf-8") as f:
        json.dump({"runs": run_summaries, "comparison": comparison},
                  f, ensure_ascii=False, indent=2)
    return report.export_summary(p, mapping, alignment_report,
                                 run_summaries, comparison, p["summary"])
