"""端到端验收：指标、三类句法案例告警/评分、独立校验分歧、确定性与版本化。

运行：python3 tests/acceptance.py
仅依赖本机 Python 与 NumPy。
"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from terrain_proof.evaluation import evaluate, load_annotated_samples  # noqa: E402
from terrain_proof.glossary import load_glossary  # noqa: E402
from terrain_proof.independent_checker import diff_with_main, run_independent_check  # noqa: E402
from terrain_proof.parser import parse_document, validate_tree  # noqa: E402
from terrain_proof.pipeline import review_document  # noqa: E402
from terrain_proof.preprocess import preprocess  # noqa: E402
from terrain_proof.extraction import extract_triples  # noqa: E402
from terrain_proof.rules import evaluate_tree  # noqa: E402
from terrain_proof.storage import ReportStore  # noqa: E402

GLOSSARY = ROOT / "data" / "glossary.json"
SAMPLES = ROOT / "data" / "annotated_samples.json"


class CheckFailed(AssertionError):
    pass


def check(name: str, condition: bool, detail: str = "") -> None:
    status = "PASS" if condition else "FAIL"
    print(f"[{status}] {name}" + (f" -- {detail}" if detail and not condition else ""))
    if not condition:
        raise CheckFailed(name)


def case_report(text: str, glossary):
    sentences = preprocess(text, glossary.terrain_list())
    trees = parse_document(sentences)
    outputs = []
    for sentence, tree in zip(sentences, trees):
        check(f"根索引自洽: {sentence.text}", validate_tree(tree) == [],
              str(validate_tree(tree)))
        triples = extract_triples(tree, glossary)
        verdict = evaluate_tree(tree, triples, glossary)
        outputs.append((tree, triples, verdict))
    return outputs


def main() -> int:
    glossary = load_glossary(GLOSSARY)

    print("== 1. 人工标注样本：依存标记准确率 + 三元组精确率/召回率 ==")
    bundle = load_annotated_samples(SAMPLES)
    check("样本全部加载且无格式错误", bundle.errors == [], str(bundle.errors))
    metrics = evaluate(bundle, glossary)
    token_metrics = metrics["token_metrics"]
    triple_metrics = metrics["triple_metrics"]
    check("词性准确率 = 1.0", token_metrics["pos_accuracy"] == 1.0,
          str(token_metrics))
    check("UAS（中心词准确率） = 1.0",
          token_metrics["uas_head_accuracy"] == 1.0, str(token_metrics))
    check("LAS（中心词+依存标签准确率） = 1.0",
          token_metrics["las_labeled_accuracy"] == 1.0, str(token_metrics))
    check("三元组精确率 = 1.0", triple_metrics["precision"] == 1.0,
          str(triple_metrics))
    check("三元组召回率 = 1.0", triple_metrics["recall"] == 1.0,
          str(triple_metrics))

    print("== 2. 三类句法案例的告警与评分 ==")
    inversion = case_report("河谷位于丘陵西侧。", glossary)[0]
    inv_rules = [alert.rule_id for alert in inversion[2].alerts]
    check("主客体颠倒触发 R01", "R01" in inv_rules, str(inv_rules))
    check("方向冲突触发 R03", "R03" in inv_rules, str(inv_rules))
    check("颠倒句评分 = 70（两条告警各扣 15）", inversion[2].score == 70.0,
          str(inversion[2].score))

    missing = case_report("城镇湖泊道路桥梁依沙盘顺序排布。", glossary)[0]
    miss_rules = [alert.rule_id for alert in missing[2].alerts]
    check("关系词缺失触发 R02", miss_rules == ["R02"], str(miss_rules))
    check("缺失句评分 = 85", missing[2].score == 85.0, str(missing[2].score))

    term_conflict = case_report("城镇挨着湖泊。", glossary)[0]
    term_rules = [alert.rule_id for alert in term_conflict[2].alerts]
    check("术语冲突触发 R04 且不误报 R02", term_rules == ["R04"],
          str(term_rules))
    check("术语冲突句评分 = 85", term_conflict[2].score == 85.0,
          str(term_conflict[2].score))

    unregistered_dir = case_report("桥梁坐落于河流左前方。", glossary)[0]
    check("未登记方位词触发 R04",
          [alert.rule_id for alert in unregistered_dir[2].alerts] == ["R04"])

    clean = case_report("丘陵位于河谷东侧。", glossary)[0]
    check("正确句子零告警且评分 100",
          clean[2].alerts == [] and clean[2].score == 100.0)

    print("== 3. 独立规则校验分歧比对 ==")
    manuscript = (ROOT / "data" / "sample_manuscript.txt").read_text(encoding="utf-8")
    sentences = preprocess(manuscript, glossary.terrain_list())
    trees = parse_document(sentences)
    independent = run_independent_check(trees, glossary)
    main_alerts = []
    for tree in trees:
        verdict = evaluate_tree(tree, extract_triples(tree, glossary), glossary)
        main_alerts.extend(alert.to_dict() for alert in verdict.alerts)
    divergence = diff_with_main(main_alerts, independent)
    check("常规稿件主流程与独立校验零分歧",
          divergence["divergence_count"] == 0, json.dumps(divergence, ensure_ascii=False))

    # 构造“依存分析错误”场景：在颠倒句上破坏主语弧标签，
    # 主流程严格抽取漏报，独立校验容错回退仍命中，形成可定位解析错误的分歧
    inv_sentences = preprocess("河谷位于丘陵西侧。", glossary.terrain_list())
    broken = parse_document(inv_sentences)[0]
    from terrain_proof.parser import DepTree
    nsubj_id = next(tok.id for tok in broken.tokens if tok.deprel == "nsubj")
    dobj_id = next(tok.id for tok in broken.tokens if tok.deprel == "dobj")
    rel_id = next(tok.id for tok in broken.tokens if tok.deprel == "root")
    swapped_tokens = []
    for tok in broken.tokens:
        if tok.id == nsubj_id:
            # 依存分析把主语弧标签错标为 dep：主流程严格按 nsubj 抽取会漏掉，
            # 独立校验按词性回退仍能重建三元组，形成可定位解析错误的分歧
            swapped_tokens.append(type(tok)(
                tok.id, tok.form, tok.pos, rel_id, "dep",
                tok.start, tok.end, tok.doc_start, tok.doc_end))
        else:
            swapped_tokens.append(tok)
    swapped_tree = DepTree(broken.sid, broken.text, broken.doc_start,
                           broken.doc_end, swapped_tokens)
    broken_independent = run_independent_check([swapped_tree], glossary)
    broken_main = []
    verdict = evaluate_tree(swapped_tree, extract_triples(swapped_tree, glossary), glossary)
    broken_main.extend(alert.to_dict() for alert in verdict.alerts)
    broken_diff = diff_with_main(broken_main, broken_independent)
    check("篡改依存弧后可被独立校验识别为分歧",
          broken_diff["divergence_count"] >= 1, json.dumps(broken_diff, ensure_ascii=False))

    print("== 4. 字符偏移逐字对齐 ==")
    aligned = all(
        sentence.text[tok.start:tok.end] == tok.form
        for sentence in sentences
        for tok in sentence.tokens
    )
    check("所有词的句内偏移与原文逐字对齐", aligned)
    doc_aligned = all(
        manuscript[tok.doc_start:tok.doc_end] == tok.form
        for sentence in sentences
        for tok in sentence.tokens
    )
    check("所有词的文档偏移与原文逐字对齐", doc_aligned)

    print("== 5. 报告确定性与版本化存储 ==")
    with tempfile.TemporaryDirectory() as tmp:
        store = ReportStore(tmp)
        first = review_document(manuscript, GLOSSARY, SAMPLES, "ms")
        result_one = store.save_report("ms", first)
        second = review_document(manuscript, GLOSSARY, SAMPLES, "ms")
        result_two = store.save_report("ms", second)
        body_one = {k: v for k, v in first.items() if k != "storage"}
        body_two = {k: v for k, v in second.items() if k != "storage"}
        check("同一输入重复运行报告主体完全一致",
              json.dumps(body_one, sort_keys=True, ensure_ascii=False)
              == json.dumps(body_two, sort_keys=True, ensure_ascii=False))
        check("重复提交识别为 unchanged",
              result_one.action == "created" and result_two.action == "unchanged")

        changed_text = manuscript + "\n城镇位于湖泊北侧。"
        changed = review_document(changed_text, GLOSSARY, SAMPLES, "ms")
        result_three = store.save_report("ms", changed)
        check("内容变化触发 updated 并升版本",
              result_three.action == "updated" and result_three.version == 2)
        versions = store.list_versions("ms")
        check("历史版本被保留（v1 归档 + latest v2）",
              len(versions) == 2 and versions[0]["version"] == 1
              and versions[1]["version"] == 2, str(versions))

    print("== 6. 样本缺失/格式不符不中断审校 ==")
    with tempfile.TemporaryDirectory() as tmp:
        bad_samples = Path(tmp) / "bad.json"
        bad_samples.write_text('{"samples": [{"id": "broken"}]}', encoding="utf-8")
        report = review_document(manuscript, GLOSSARY, bad_samples, "graceful")
        errors = report["evaluation"]["load_errors"]
        check("坏样本产生明确错误信息且审校继续",
              report["status"] == "ok" and bool(errors), str(errors))
        missing_report = review_document(manuscript, GLOSSARY,
                                         Path(tmp) / "missing.json", "graceful2")
        check("样本缺失不中断审校",
              missing_report["status"] == "ok"
              and missing_report["evaluation"]["load_errors"])

    print("\n全部验收通过。")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except CheckFailed as exc:
        print(f"\n验收失败: {exc}", file=sys.stderr)
        raise SystemExit(1)
