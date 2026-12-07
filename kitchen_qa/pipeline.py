"""离线解析流水线编排。"""

import json
import os
from datetime import datetime, timezone

from .analyzer import (
    arbitrate_answer_types,
    build_predicate_args,
    classify_question,
    detect_missing_slots,
    ensure_known_predicate,
    match_steps,
)
from .errors import ERROR_MESSAGES, PipelineError
from .lexicon import Lexicon
from .parser import build_focus_paths, parse_dependency
from .storage import connect, save_run
from .tokenizer import split_sentences, tokenize


def load_resources(data_dir):
    lexicon = Lexicon(os.path.join(data_dir, "lexicon.json"))
    with open(os.path.join(data_dir, "mapping_rules.json"), encoding="utf-8") as handle:
        rules = json.load(handle)
    with open(os.path.join(data_dir, "steps.json"), encoding="utf-8") as handle:
        steps = json.load(handle)
    return lexicon, rules, steps


def read_questions(path):
    with open(path, "r", encoding="utf-8") as handle:
        lines = handle.read().splitlines()
    questions = []
    for index, line in enumerate(lines, start=1):
        questions.append(("Q%02d" % index, line))
    return questions


def analyze_segment(segment, qid, lexicon, rules, steps):
    """完成单句的完整解析，返回一条可落库记录。"""
    text = segment["text"]
    segment_index = segment["segment_index"]
    tokens = tokenize(text, lexicon)
    heads, relations, root_idx = parse_dependency(tokens)
    ensure_known_predicate(tokens, root_idx)
    for token in tokens:
        token["head"] = heads[token["id"]]
        token["relation"] = relations[token["id"]]
    focus_paths = build_focus_paths(tokens, heads, relations, root_idx)
    q_type, evidences, type_conflict = classify_question(
        tokens, focus_paths, root_idx
    )
    predicate_args = build_predicate_args(tokens, heads, relations, root_idx)
    expected_types, answer_candidates, answer_conflict = arbitrate_answer_types(
        tokens, predicate_args, q_type, rules
    )
    missing_slots = detect_missing_slots(tokens, q_type, rules)
    candidate_steps, no_match_reason = match_steps(
        tokens, predicate_args, q_type, steps
    )
    return {
        "qid": qid,
        "segment_index": segment_index,
        "raw_text": text,
        "status": "success",
        "tokens": tokens,
        "dependency_tree": [
            {
                "token_id": token["id"],
                "form": token["form"],
                "head": token["head"],
                "relation": token["relation"],
            }
            for token in tokens
        ],
        "focus_paths": focus_paths,
        "question_type": q_type,
        "type_evidences": evidences,
        "type_conflict": type_conflict,
        "predicate_args": predicate_args,
        "expected_answer_types": expected_types,
        "answer_type_candidates": answer_candidates,
        "answer_conflict": answer_conflict,
        "missing_slots": missing_slots,
        "candidate_steps": candidate_steps,
        "no_match_reason": no_match_reason,
    }


def _failure_record(qid, segment_index, raw_text, code):
    return {
        "qid": qid,
        "segment_index": segment_index,
        "raw_text": raw_text,
        "status": "failure",
        "error_code": code,
        "error_message": ERROR_MESSAGES[code],
        "tokens": [],
        "dependency_tree": [],
        "focus_paths": [],
        "question_type": None,
        "type_evidences": [],
        "type_conflict": False,
        "predicate_args": None,
        "expected_answer_types": [],
        "answer_type_candidates": [],
        "answer_conflict": False,
        "missing_slots": [],
        "candidate_steps": [],
        "no_match_reason": "",
    }


def process_question(qid, text, lexicon, rules, steps):
    """处理一条提问（可能含多个句子），单句失败不影响其余句子。"""
    records = []
    if len(text.strip()) == 0:
        return [_failure_record(qid, 1, text, "E_EMPTY")]
    if all(
        lexicon.is_punct(char) or char.isspace() for char in text
    ):
        return [_failure_record(qid, 1, text, "E_PUNCT")]
    sentences, split_failures = split_sentences(text, lexicon)
    for segment_index, raw_text, code in split_failures:
        records.append(_failure_record(qid, segment_index, raw_text, code))
    for segment in sentences:
        try:
            records.append(
                analyze_segment(segment, qid, lexicon, rules, steps)
            )
        except PipelineError as error:
            records.append(
                _failure_record(
                    qid,
                    segment["segment_index"],
                    segment["text"],
                    error.code,
                )
            )
    return records


def run_pipeline(data_dir, input_path, db_path, run_id=None):
    lexicon, rules, steps = load_resources(data_dir)
    questions = read_questions(input_path)
    all_records = []
    for qid, text in questions:
        all_records.extend(process_question(qid, text, lexicon, rules, steps))
    success_count = sum(
        1 for record in all_records if record["status"] == "success"
    )
    failure_count = len(all_records) - success_count
    if run_id is None:
        run_id = "run-%s-%d" % (
            datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S"),
            os.getpid(),
        )
    created_at = datetime.now(timezone.utc).isoformat()
    connection = connect(db_path)
    try:
        save_run(
            connection,
            run_id,
            created_at,
            os.path.basename(input_path),
            all_records,
            success_count,
            failure_count,
        )
    finally:
        connection.close()
    return {
        "run_id": run_id,
        "created_at": created_at,
        "source_file": os.path.basename(input_path),
        "success_count": success_count,
        "failure_count": failure_count,
        "records": all_records,
    }
