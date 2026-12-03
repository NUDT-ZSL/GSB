"""SQLite persistence and current-version query helpers."""

from __future__ import annotations

from dataclasses import asdict
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
from typing import Any
import uuid

from .data import Dataset
from .evaluate import evaluate_dataset
from .lineage import LineageResult
from .merge import CandidatePair, MergeResult, ParagraphGroup


SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE runs (
    run_id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    input_hash TEXT NOT NULL,
    input_paths_json TEXT NOT NULL,
    merge_threshold REAL NOT NULL,
    support_floor REAL NOT NULL,
    status TEXT NOT NULL,
    is_current INTEGER NOT NULL DEFAULT 0,
    previous_run_id TEXT
);

CREATE TABLE lectures (
    run_id TEXT NOT NULL,
    lecture_id TEXT NOT NULL,
    title TEXT NOT NULL,
    PRIMARY KEY (run_id, lecture_id)
);

CREATE TABLE versions (
    run_id TEXT NOT NULL,
    lecture_id TEXT NOT NULL,
    version_id TEXT NOT NULL,
    revision_no INTEGER NOT NULL,
    label TEXT NOT NULL,
    PRIMARY KEY (run_id, lecture_id, version_id)
);

CREATE TABLE paragraphs (
    run_id TEXT NOT NULL,
    lecture_id TEXT NOT NULL,
    version_id TEXT NOT NULL,
    paragraph_id TEXT NOT NULL,
    order_no INTEGER NOT NULL,
    text TEXT NOT NULL,
    normalized_text TEXT NOT NULL,
    tokens_json TEXT NOT NULL,
    step_count INTEGER NOT NULL,
    anomalies_json TEXT NOT NULL,
    PRIMARY KEY (run_id, paragraph_id)
);

CREATE TABLE formulas (
    run_id TEXT NOT NULL,
    formula_id TEXT NOT NULL,
    lecture_id TEXT NOT NULL,
    version_id TEXT NOT NULL,
    paragraph_id TEXT NOT NULL,
    order_no INTEGER NOT NULL,
    step_index INTEGER NOT NULL,
    source_latex TEXT NOT NULL,
    normalized_formula TEXT NOT NULL,
    signature TEXT NOT NULL,
    shape_signature TEXT NOT NULL,
    independent_signature TEXT NOT NULL,
    signature_parts_json TEXT NOT NULL,
    ast_json TEXT NOT NULL,
    literal_values_json TEXT NOT NULL,
    parse_status TEXT NOT NULL,
    anomalies_json TEXT NOT NULL,
    PRIMARY KEY (run_id, formula_id)
);

CREATE TABLE tokens (
    run_id TEXT NOT NULL,
    paragraph_id TEXT NOT NULL,
    position INTEGER NOT NULL,
    token TEXT NOT NULL,
    token_kind TEXT NOT NULL,
    PRIMARY KEY (run_id, paragraph_id, position)
);

CREATE TABLE steps (
    run_id TEXT NOT NULL,
    step_id TEXT NOT NULL,
    paragraph_id TEXT NOT NULL,
    step_index INTEGER NOT NULL,
    step_text TEXT NOT NULL,
    tokens_json TEXT NOT NULL,
    formula_ids_json TEXT NOT NULL,
    anomalies_json TEXT NOT NULL,
    PRIMARY KEY (run_id, step_id)
);

CREATE TABLE candidate_pairs (
    run_id TEXT NOT NULL,
    pair_id TEXT NOT NULL,
    lecture_id TEXT NOT NULL,
    left_paragraph_id TEXT NOT NULL,
    right_paragraph_id TEXT NOT NULL,
    left_version_id TEXT NOT NULL,
    right_version_id TEXT NOT NULL,
    score REAL NOT NULL,
    lexical_score REAL NOT NULL,
    signature_score REAL NOT NULL,
    step_score REAL NOT NULL,
    order_score REAL NOT NULL,
    raw_score REAL NOT NULL,
    components_json TEXT NOT NULL,
    conflict_flag INTEGER NOT NULL,
    variant_hint TEXT NOT NULL,
    reasons_json TEXT NOT NULL,
    conflict_reasons_json TEXT NOT NULL,
    PRIMARY KEY (run_id, pair_id)
);

CREATE TABLE step_alignments (
    run_id TEXT NOT NULL,
    pair_id TEXT NOT NULL,
    left_step_index INTEGER NOT NULL,
    right_step_index INTEGER NOT NULL,
    score REAL NOT NULL,
    text_score REAL NOT NULL,
    formula_score REAL NOT NULL,
    alignment_type TEXT NOT NULL,
    formula_variant INTEGER NOT NULL,
    PRIMARY KEY (run_id, pair_id, left_step_index, right_step_index)
);

CREATE TABLE groups (
    run_id TEXT NOT NULL,
    group_id TEXT NOT NULL,
    lecture_id TEXT NOT NULL,
    score REAL NOT NULL,
    confidence REAL NOT NULL,
    difference_type TEXT NOT NULL,
    low_confidence INTEGER NOT NULL,
    conflict_flag INTEGER NOT NULL,
    member_count INTEGER NOT NULL,
    score_breakdown_json TEXT NOT NULL,
    reasons_json TEXT NOT NULL,
    evidence_json TEXT NOT NULL,
    counterpart_group_ids_json TEXT NOT NULL,
    PRIMARY KEY (run_id, group_id)
);

CREATE TABLE group_members (
    run_id TEXT NOT NULL,
    group_id TEXT NOT NULL,
    paragraph_id TEXT NOT NULL,
    lecture_id TEXT NOT NULL,
    version_id TEXT NOT NULL,
    order_no INTEGER NOT NULL,
    membership_score REAL NOT NULL,
    PRIMARY KEY (run_id, paragraph_id)
);

CREATE TABLE differences (
    run_id TEXT NOT NULL,
    difference_id TEXT NOT NULL,
    group_id TEXT NOT NULL,
    lecture_id TEXT NOT NULL,
    from_version TEXT NOT NULL,
    to_version TEXT NOT NULL,
    difference_type TEXT NOT NULL,
    severity TEXT NOT NULL,
    reason TEXT NOT NULL,
    evidence_json TEXT NOT NULL,
    PRIMARY KEY (run_id, difference_id)
);

CREATE TABLE lineage_snapshots (
    run_id TEXT NOT NULL,
    group_id TEXT NOT NULL,
    lecture_id TEXT NOT NULL,
    version_id TEXT NOT NULL,
    revision_no INTEGER NOT NULL,
    present INTEGER NOT NULL,
    paragraph_ids_json TEXT NOT NULL,
    orders_json TEXT NOT NULL,
    difference_type TEXT NOT NULL,
    next_difference_type TEXT NOT NULL,
    evidence_json TEXT NOT NULL,
    PRIMARY KEY (run_id, group_id, version_id)
);

CREATE TABLE lineage_edges (
    run_id TEXT NOT NULL,
    group_id TEXT NOT NULL,
    lecture_id TEXT NOT NULL,
    from_version TEXT NOT NULL,
    to_version TEXT NOT NULL,
    from_paragraph_ids_json TEXT NOT NULL,
    to_paragraph_ids_json TEXT NOT NULL,
    transition_type TEXT NOT NULL,
    evidence_json TEXT NOT NULL,
    PRIMARY KEY (run_id, group_id, from_version, to_version)
);

CREATE TABLE anomalies (
    run_id TEXT NOT NULL,
    anomaly_id TEXT NOT NULL,
    lecture_id TEXT,
    paragraph_id TEXT,
    formula_id TEXT,
    pair_id TEXT,
    step_index INTEGER,
    anomaly_type TEXT NOT NULL,
    detail TEXT NOT NULL,
    severity TEXT NOT NULL,
    PRIMARY KEY (run_id, anomaly_id)
);

CREATE TABLE low_confidence (
    run_id TEXT NOT NULL,
    item_id TEXT NOT NULL,
    item_type TEXT NOT NULL,
    lecture_id TEXT NOT NULL,
    group_id TEXT,
    pair_id TEXT,
    score REAL NOT NULL,
    reason_json TEXT NOT NULL,
    PRIMARY KEY (run_id, item_id)
);

CREATE TABLE review_conflicts (
    run_id TEXT NOT NULL,
    review_id TEXT NOT NULL,
    lecture_id TEXT NOT NULL,
    pair_id TEXT NOT NULL,
    left_paragraph_id TEXT NOT NULL,
    right_paragraph_id TEXT NOT NULL,
    left_group_id TEXT,
    right_group_id TEXT,
    raw_score REAL NOT NULL,
    penalized_score REAL NOT NULL,
    reasons_json TEXT NOT NULL,
    status TEXT NOT NULL,
    PRIMARY KEY (run_id, review_id)
);

CREATE TABLE assignment_history (
    run_id TEXT NOT NULL,
    lecture_id TEXT NOT NULL,
    paragraph_id TEXT NOT NULL,
    group_id TEXT NOT NULL,
    assignment_version INTEGER NOT NULL,
    assigned_at TEXT NOT NULL,
    is_active INTEGER NOT NULL,
    superseded_by_run_id TEXT,
    PRIMARY KEY (run_id, paragraph_id)
);

CREATE TABLE annotation_checks (
    run_id TEXT NOT NULL,
    lecture_id TEXT NOT NULL,
    check_type TEXT NOT NULL,
    expected_json TEXT NOT NULL,
    actual_json TEXT NOT NULL,
    passed INTEGER NOT NULL,
    detail_json TEXT NOT NULL,
    PRIMARY KEY (run_id, lecture_id, check_type)
);

CREATE TABLE evaluation_summary (
    run_id TEXT PRIMARY KEY,
    passed INTEGER NOT NULL,
    detail_json TEXT NOT NULL
);

CREATE INDEX idx_paragraph_id ON paragraphs(run_id, paragraph_id);
CREATE INDEX idx_formula_signature ON formulas(run_id, signature);
CREATE INDEX idx_formula_shape ON formulas(run_id, shape_signature);
CREATE INDEX idx_group_member ON group_members(run_id, group_id);
CREATE INDEX idx_candidate_left ON candidate_pairs(run_id, left_paragraph_id);
CREATE INDEX idx_candidate_right ON candidate_pairs(run_id, right_paragraph_id);
CREATE INDEX idx_difference_group ON differences(run_id, group_id);
CREATE INDEX idx_history_paragraph ON assignment_history(paragraph_id, is_active);

CREATE VIEW current_run AS
SELECT run_id
FROM runs
WHERE is_current = 1 AND status = 'completed'
ORDER BY created_at DESC
LIMIT 1;

CREATE VIEW current_assignments AS
SELECT h.*
FROM assignment_history h
JOIN runs r ON r.run_id = h.run_id
WHERE r.is_current = 1
  AND r.status = 'completed'
  AND h.is_active = 1;

CREATE VIEW current_groups AS
SELECT g.*
FROM groups g
WHERE g.run_id = (SELECT run_id FROM current_run);

CREATE VIEW current_group_members AS
SELECT gm.*
FROM group_members gm
WHERE gm.run_id = (SELECT run_id FROM current_run);
"""


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _anomaly_id(run_id: str, index: int, anomaly: dict[str, Any]) -> str:
    payload = run_id + "\x1f" + str(index) + "\x1f" + _json(anomaly)
    return "A-" + hashlib.sha1(payload.encode("utf-8")).hexdigest()[:14]


def _difference_id(run_id: str, group_id: str) -> str:
    payload = run_id + "\x1f" + group_id
    return "D-" + hashlib.sha1(payload.encode("utf-8")).hexdigest()[:14]


def _review_id(run_id: str, pair_id: str) -> str:
    payload = run_id + "\x1f" + pair_id
    return "C-" + hashlib.sha1(payload.encode("utf-8")).hexdigest()[:14]


def _token_kind(token: str) -> str:
    if token.startswith("F") and token[1:].isdigit():
        return "formula_placeholder"
    if re_number(token):
        return "number"
    if token.isascii():
        return "ascii"
    if all("\u4e00" <= char <= "\u9fff" for char in token):
        return "cjk"
    return "symbol"


def re_number(token: str) -> bool:
    try:
        float(token.replace("/", "") if token.count("/") > 1 else token)
    except ValueError:
        return False
    return bool(token) and token[0].isdigit()


def _membership_scores(result: MergeResult, group: ParagraphGroup) -> dict[str, float]:
    if len(group.members) == 1:
        return {group.members[0].paragraph_id: 1.0}
    scores: dict[str, float] = {}
    for member in group.members:
        related = [
            pair.comparison.score for pair in result.candidates
            if member.paragraph_id in pair.key
            and (pair.left_id in group.member_ids)
            and (pair.right_id in group.member_ids)
            and not pair.comparison.conflict
        ]
        scores[member.paragraph_id] = (
            round(sum(related) / len(related), 6) if related else 0.0
        )
    return scores


def open_database(path: str | Path, *, replace: bool = False) -> sqlite3.Connection:
    db_path = Path(path)
    if replace and db_path.exists():
        db_path.unlink()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(str(db_path))
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA journal_mode = WAL")
    connection.execute("PRAGMA foreign_keys = ON")
    has_runs_table = connection.execute(
        """
        SELECT 1 FROM sqlite_master
        WHERE type = 'table' AND name = 'runs'
        """
    ).fetchone()
    if not has_runs_table:
        connection.executescript(SCHEMA)
    return connection


def persist_run(
    connection: sqlite3.Connection,
    *,
    dataset: Dataset,
    merge_results: list[MergeResult],
    lineages: list[LineageResult],
    merge_threshold: float,
    support_floor: float,
    input_path: str,
) -> dict[str, Any]:
    created_at = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
    run_seed = dataset.input_hash + created_at + uuid.uuid4().hex
    run_id = "R-" + hashlib.sha1(run_seed.encode("utf-8")).hexdigest()[:16]
    previous = connection.execute(
        "SELECT run_id FROM runs WHERE is_current = 1 ORDER BY created_at DESC LIMIT 1"
    ).fetchone()
    previous_run_id = previous["run_id"] if previous else None
    connection.execute("UPDATE runs SET is_current = 0")
    connection.execute(
        "UPDATE assignment_history SET is_active = 0, superseded_by_run_id = ? "
        "WHERE is_active = 1",
        (run_id,),
    )
    connection.execute(
        """
        INSERT INTO runs(run_id, created_at, input_hash, input_paths_json,
                         merge_threshold, support_floor, status, is_current,
                         previous_run_id)
        VALUES (?, ?, ?, ?, ?, ?, 'running', 1, ?)
        """,
        (
            run_id, created_at, dataset.input_hash,
            _json(dataset.source_paths), merge_threshold, support_floor,
            previous_run_id,
        ),
    )

    for lecture in dataset.lectures:
        connection.execute(
            "INSERT INTO lectures(run_id, lecture_id, title) VALUES (?, ?, ?)",
            (run_id, lecture.lecture_id, lecture.title),
        )
        for version in lecture.versions:
            connection.execute(
                """
                INSERT INTO versions(run_id, lecture_id, version_id, revision_no, label)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    run_id, lecture.lecture_id, version.version_id,
                    version.revision_no, version.label,
                ),
            )
            for paragraph in version.paragraphs:
                connection.execute(
                    """
                    INSERT INTO paragraphs(run_id, lecture_id, version_id,
                        paragraph_id, order_no, text, normalized_text,
                        tokens_json, step_count, anomalies_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id, lecture.lecture_id, version.version_id,
                        paragraph.paragraph_id, paragraph.order_no,
                        paragraph.text, paragraph.normalized_text,
                        _json(paragraph.tokens), len(paragraph.steps),
                        _json(paragraph.anomalies),
                    ),
                )
                for position, token in enumerate(paragraph.tokens):
                    connection.execute(
                        """
                        INSERT INTO tokens(run_id, paragraph_id, position, token, token_kind)
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        (run_id, paragraph.paragraph_id, position, token,
                         _token_kind(token)),
                    )
                for formula in paragraph.formulas:
                    result = formula.result
                    connection.execute(
                        """
                        INSERT INTO formulas(run_id, formula_id, lecture_id,
                            version_id, paragraph_id, order_no, step_index,
                            source_latex, normalized_formula, signature,
                            shape_signature, independent_signature,
                            signature_parts_json, ast_json, literal_values_json,
                            parse_status, anomalies_json)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            run_id, formula.formula_id, formula.lecture_id,
                            formula.version_id, formula.paragraph_id,
                            formula.order_no, formula.step_index,
                            formula.source_latex, result.normalized,
                            result.signature, result.shape_signature,
                            result.independent_signature,
                            _json(result.signature_parts),
                            _json(result.ast), _json(result.literal_values),
                            result.parse_status, _json(result.anomalies),
                        ),
                    )
                for step in paragraph.steps:
                    connection.execute(
                        """
                        INSERT INTO steps(run_id, step_id, paragraph_id, step_index,
                            step_text, tokens_json, formula_ids_json, anomalies_json)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            run_id, step.step_id, paragraph.paragraph_id,
                            step.index, step.text, _json(step.tokens),
                            _json([formula.formula_id for formula in step.formulas]),
                            _json(step.anomalies),
                        ),
                    )

    group_of_paragraph: dict[str, str] = {}
    for result in merge_results:
        for group in result.groups:
            for member in group.members:
                group_of_paragraph[member.paragraph_id] = group.group_id

    for result in merge_results:
        lecture = result.lecture
        for pair in result.candidates:
            comparison = pair.comparison
            connection.execute(
                """
                INSERT INTO candidate_pairs(run_id, pair_id, lecture_id,
                    left_paragraph_id, right_paragraph_id,
                    left_version_id, right_version_id,
                    score, lexical_score, signature_score, step_score,
                    order_score, raw_score, components_json, conflict_flag,
                    variant_hint, reasons_json, conflict_reasons_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id, pair.pair_id, lecture.lecture_id,
                    pair.left_id, pair.right_id,
                    comparison.left.version_id, comparison.right.version_id,
                    comparison.score, comparison.lexical_score,
                    comparison.signature_score, comparison.step_score,
                    comparison.order_score,
                    comparison.components.get("raw_score", comparison.score),
                    _json(comparison.components),
                    int(comparison.conflict), comparison.variant_hint,
                    _json(comparison.reasons),
                    _json(comparison.conflict_reasons),
                ),
            )
            for match in comparison.step_alignment.matches:
                connection.execute(
                    """
                    INSERT INTO step_alignments(run_id, pair_id,
                        left_step_index, right_step_index, score, text_score,
                        formula_score, alignment_type, formula_variant)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id, pair.pair_id, match.left_index,
                        match.right_index, match.score, match.text_score,
                        match.formula_score, match.alignment_type,
                        int(match.formula_variant),
                    ),
                )

        for group in result.groups:
            first_version = group.members[0].version_id
            last_version = group.members[-1].version_id
            severity = (
                "warning" if group.difference_type == "conflict"
                else "info" if group.difference_type in ("replacement", "addition")
                else "debug"
            )
            connection.execute(
                """
                INSERT INTO groups(run_id, group_id, lecture_id, score,
                    confidence, difference_type, low_confidence, conflict_flag,
                    member_count, score_breakdown_json, reasons_json,
                    evidence_json, counterpart_group_ids_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id, group.group_id, lecture.lecture_id, group.score,
                    group.confidence, group.difference_type,
                    int(group.low_confidence), int(group.conflict),
                    len(group.members), _json(group.score_breakdown),
                    _json(group.reasons), _json(group.difference_evidence),
                    _json(group.counterpart_group_ids),
                ),
            )
            membership = _membership_scores(result, group)
            for member in group.members:
                connection.execute(
                    """
                    INSERT INTO group_members(run_id, group_id, paragraph_id,
                        lecture_id, version_id, order_no, membership_score)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id, group.group_id, member.paragraph_id,
                        lecture.lecture_id, member.version_id,
                        member.order_no, membership.get(member.paragraph_id, 0.0),
                    ),
                )
            connection.execute(
                """
                INSERT INTO differences(run_id, difference_id, group_id,
                    lecture_id, from_version, to_version, difference_type,
                    severity, reason, evidence_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id, _difference_id(run_id, group.group_id),
                    group.group_id, lecture.lecture_id, first_version,
                    last_version, group.difference_type, severity,
                    "; ".join(group.reasons), _json(group.difference_evidence),
                ),
            )
            if group.low_confidence:
                connection.execute(
                    """
                    INSERT INTO low_confidence(run_id, item_id, item_type,
                        lecture_id, group_id, pair_id, score, reason_json)
                    VALUES (?, ?, 'group', ?, ?, NULL, ?, ?)
                    """,
                    (
                        run_id, "L-" + group.group_id, lecture.lecture_id,
                        group.group_id, group.confidence,
                        _json({"reasons": group.reasons, "confidence": group.confidence}),
                    ),
                )

    for result in merge_results:
        lecture = result.lecture
        for pair in result.exclusions:
            left_group = group_of_paragraph.get(pair.left_id)
            right_group = group_of_paragraph.get(pair.right_id)
            raw_score = pair.comparison.components.get(
                "raw_score", pair.comparison.score
            )
            connection.execute(
                """
                INSERT INTO review_conflicts(run_id, review_id, lecture_id,
                    pair_id, left_paragraph_id, right_paragraph_id,
                    left_group_id, right_group_id, raw_score, penalized_score,
                    reasons_json, status)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending_review')
                """,
                (
                    run_id, _review_id(run_id, pair.pair_id),
                    lecture.lecture_id, pair.pair_id,
                    pair.left_id, pair.right_id, left_group, right_group,
                    raw_score, pair.comparison.score,
                    _json(pair.comparison.conflict_reasons),
                ),
            )
        for pair in result.candidates:
            if (
                not pair.comparison.conflict
                and 0.25 <= pair.comparison.score < 0.62
            ):
                item_id = "L-" + pair.pair_id
                connection.execute(
                    """
                    INSERT OR IGNORE INTO low_confidence(
                        run_id, item_id, item_type, lecture_id, group_id,
                        pair_id, score, reason_json)
                    VALUES (?, ?, 'candidate_pair', ?, NULL, ?, ?, ?)
                    """,
                    (
                        run_id, item_id, lecture.lecture_id, pair.pair_id,
                        pair.comparison.score,
                        _json({
                            "reasons": pair.comparison.reasons,
                            "below_confident_merge_threshold": 0.62,
                        }),
                    ),
                )
        for anomaly_index, anomaly in enumerate(result.anomalies):
            connection.execute(
                """
                INSERT INTO anomalies(run_id, anomaly_id, lecture_id,
                    paragraph_id, formula_id, pair_id, step_index,
                    anomaly_type, detail, severity)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id, _anomaly_id(run_id, anomaly_index, anomaly),
                    anomaly.get("lecture_id", lecture.lecture_id),
                    anomaly.get("paragraph_id"), anomaly.get("formula_id"),
                    anomaly.get("pair_id"), anomaly.get("step_index"),
                    anomaly.get("type", "unknown"),
                    _json(anomaly), anomaly.get("severity", "info"),
                ),
            )

    for lineage in lineages:
        for snapshot in lineage.snapshots:
            connection.execute(
                """
                INSERT INTO lineage_snapshots(run_id, group_id, lecture_id,
                    version_id, revision_no, present, paragraph_ids_json,
                    orders_json, difference_type, next_difference_type,
                    evidence_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id, snapshot.group_id, snapshot.lecture_id,
                    snapshot.version_id, snapshot.revision_no,
                    int(snapshot.present), _json(snapshot.paragraph_ids),
                    _json(snapshot.orders), snapshot.difference_type,
                    snapshot.next_difference_type, _json(snapshot.evidence),
                ),
            )
        for edge in lineage.edges:
            connection.execute(
                """
                INSERT INTO lineage_edges(run_id, group_id, lecture_id,
                    from_version, to_version, from_paragraph_ids_json,
                    to_paragraph_ids_json, transition_type, evidence_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id, edge.group_id, edge.lecture_id, edge.from_version,
                    edge.to_version, _json(edge.from_paragraph_ids),
                    _json(edge.to_paragraph_ids), edge.transition_type,
                    _json(edge.evidence),
                ),
            )

    for result in merge_results:
        for group in result.groups:
            for member in group.members:
                prior = connection.execute(
                    """
                    SELECT COALESCE(MAX(assignment_version), 0) AS version
                    FROM assignment_history
                    WHERE lecture_id = ? AND paragraph_id = ?
                    """,
                    (member.lecture_id, member.paragraph_id),
                ).fetchone()
                assignment_version = int(prior["version"]) + 1
                connection.execute(
                    """
                    INSERT INTO assignment_history(run_id, lecture_id,
                        paragraph_id, group_id, assignment_version, assigned_at,
                        is_active, superseded_by_run_id)
                    VALUES (?, ?, ?, ?, ?, ?, 1, NULL)
                    """,
                    (
                        run_id, member.lecture_id, member.paragraph_id,
                        group.group_id, assignment_version, created_at,
                    ),
                )

    evaluation = evaluate_dataset(dataset, merge_results)
    connection.execute(
        """
        INSERT INTO evaluation_summary(run_id, passed, detail_json)
        VALUES (?, ?, ?)
        """,
        (run_id, int(evaluation["passed"]), _json(evaluation)),
    )
    annotations = dataset.annotation_by_lecture()
    for check in evaluation["lecture_checks"]:
        if "grouping" not in check:
            continue
        lecture_id = check["lecture_id"]
        annotation = annotations[lecture_id]
        expected = {
            "groups": annotation.expected_groups,
            "correspondences": [asdict(item) for item in annotation.correspondences],
        }
        connection.execute(
            """
            INSERT INTO annotation_checks(run_id, lecture_id, check_type,
                expected_json, actual_json, passed, detail_json)
            VALUES (?, ?, 'grouping_and_variation', ?, ?, ?, ?)
            """,
            (
                run_id, lecture_id, _json(expected), _json(check),
                int(
                    check["grouping"]["pair_f1"] >= 0.95
                    and check["variation"]["accuracy"] >= 0.95
                ),
                _json(check),
            ),
        )
    for check in evaluation["signature_checks"]:
        connection.execute(
            """
            INSERT INTO annotation_checks(run_id, lecture_id, check_type,
                expected_json, actual_json, passed, detail_json)
            VALUES (?, ?, 'independent_signature', '{}', ?, ?, ?)
            """,
            (
                run_id, check["lecture_id"], _json(check),
                int(check["agreement_rate"] >= 0.99), _json(check),
            ),
        )

    connection.execute(
        "UPDATE runs SET status = 'completed' WHERE run_id = ?", (run_id,)
    )
    connection.commit()
    report = build_report(
        dataset=dataset,
        merge_results=merge_results,
        lineages=lineages,
        run_id=run_id,
        created_at=created_at,
        previous_run_id=previous_run_id,
        evaluation=evaluation,
        input_path=input_path,
        merge_threshold=merge_threshold,
        support_floor=support_floor,
    )
    return report


def _stats(merge_results: list[MergeResult], evaluation: dict[str, Any]) -> dict[str, Any]:
    difference_counts = {"replacement": 0, "addition": 0, "conflict": 0}
    other_counts: dict[str, int] = {}
    for result in merge_results:
        for group in result.groups:
            if group.difference_type in difference_counts:
                difference_counts[group.difference_type] += 1
            else:
                other_counts[group.difference_type] = (
                    other_counts.get(group.difference_type, 0) + 1
                )
    anomaly_counts: dict[str, int] = {}
    for result in merge_results:
        for anomaly in result.anomalies:
            anomaly_type = anomaly.get("type", "unknown")
            anomaly_counts[anomaly_type] = anomaly_counts.get(anomaly_type, 0) + 1
    return {
        "lecture_count": len(merge_results),
        "group_count": sum(len(result.groups) for result in merge_results),
        "candidate_pair_count": sum(
            len(result.candidates) for result in merge_results
        ),
        "conflict_pair_count": sum(
            len(result.exclusions) for result in merge_results
        ),
        "difference_counts": difference_counts,
        "other_difference_counts": other_counts,
        "anomaly_counts": anomaly_counts,
        "low_confidence_group_count": sum(
            1 for result in merge_results for group in result.groups
            if group.low_confidence
        ),
        "annotation_checks": evaluation["lecture_checks"],
        "signature_checks": evaluation["signature_checks"],
    }


def build_report(
    *,
    dataset: Dataset,
    merge_results: list[MergeResult],
    lineages: list[LineageResult],
    run_id: str,
    created_at: str,
    previous_run_id: str | None,
    evaluation: dict[str, Any],
    input_path: str,
    merge_threshold: float,
    support_floor: float,
) -> dict[str, Any]:
    lineage_by_lecture = {
        lineage.edges[0].lecture_id if lineage.edges else result.lecture.lecture_id:
        lineage
        for lineage, result in zip(lineages, merge_results)
    }
    lecture_reports: list[dict[str, Any]] = []
    for result in merge_results:
        lecture = result.lecture
        paragraph_reports = []
        for paragraph in lecture.paragraphs():
            paragraph_reports.append({
                "paragraph_id": paragraph.paragraph_id,
                "version_id": paragraph.version_id,
                "order": paragraph.order_no,
                "text": paragraph.text,
                "normalized_text": paragraph.normalized_text,
                "tokens": paragraph.tokens,
                "steps": [
                    {
                        "step_id": step.step_id,
                        "step_index": step.index + 1,
                        "text": step.text,
                        "tokens": step.tokens,
                        "formula_ids": [
                            formula.formula_id for formula in step.formulas
                        ],
                        "anomalies": step.anomalies,
                    }
                    for step in paragraph.steps
                ],
                "formulas": [
                    {
                        "formula_id": formula.formula_id,
                        "source_latex": formula.source_latex,
                        "normalized_formula": formula.result.normalized,
                        "signature": formula.result.signature,
                        "shape_signature": formula.result.shape_signature,
                        "independent_signature": formula.result.independent_signature,
                        "signature_parts": formula.result.signature_parts,
                        "literal_values": formula.result.literal_values,
                        "parse_status": formula.result.parse_status,
                        "anomalies": formula.result.anomalies,
                    }
                    for formula in paragraph.formulas
                ],
                "anomalies": paragraph.anomalies,
            })
        group_reports = []
        for group in result.groups:
            group_reports.append({
                "group_id": group.group_id,
                "members": group.member_ids,
                "versions_present": group.version_ids(),
                "score": group.score,
                "score_breakdown": group.score_breakdown,
                "confidence": group.confidence,
                "low_confidence": group.low_confidence,
                "difference_type": group.difference_type,
                "difference_evidence": group.difference_evidence,
                "reasons": group.reasons,
                "conflict": group.conflict,
                "counterpart_group_ids": group.counterpart_group_ids,
            })
        candidate_reports = []
        for pair in result.candidates:
            comparison = pair.comparison
            candidate_reports.append({
                "pair_id": pair.pair_id,
                "left": pair.left_id,
                "right": pair.right_id,
                "score": comparison.score,
                "score_breakdown": comparison.components,
                "variant_hint": comparison.variant_hint,
                "conflict": comparison.conflict,
                "reasons": comparison.reasons,
                "step_alignment": [
                    {
                        "left_step": match.left_index + 1,
                        "right_step": match.right_index + 1,
                        "left_occurrence": match.left_index + 1,
                        "right_occurrence": match.right_index + 1,
                        "score": match.score,
                        "text_score": match.text_score,
                        "formula_score": match.formula_score,
                        "alignment_type": match.alignment_type,
                    }
                    for match in comparison.step_alignment.matches
                ],
                "unmatched_left_steps": [
                    index + 1 for index in comparison.step_alignment.unmatched_left
                ],
                "unmatched_right_steps": [
                    index + 1 for index in comparison.step_alignment.unmatched_right
                ],
                "order_score": comparison.order_score,
                "conflict_reasons": comparison.conflict_reasons,
            })
        lineage = lineage_by_lecture.get(lecture.lecture_id)
        lecture_reports.append({
            "lecture_id": lecture.lecture_id,
            "title": lecture.title,
            "versions": [
                {
                    "version_id": version.version_id,
                    "revision_no": version.revision_no,
                    "label": version.label,
                    "paragraph_ids": [
                        paragraph.paragraph_id for paragraph in version.paragraphs
                    ],
                }
                for version in lecture.versions
            ],
            "paragraphs": paragraph_reports,
            "groups": group_reports,
            "candidate_pairs": candidate_reports,
            "exclusions": [
                {
                    "pair_id": pair.pair_id,
                    "left": pair.left_id,
                    "right": pair.right_id,
                    "reasons": pair.comparison.conflict_reasons,
                }
                for pair in result.exclusions
            ],
            "low_confidence_groups": [
                group.group_id for group in result.groups if group.low_confidence
            ],
            "anomalies": result.anomalies,
            "lineage": (
                {
                    "snapshots": [asdict(item) for item in lineage.snapshots],
                    "edges": [asdict(item) for item in lineage.edges],
                }
                if lineage else {"snapshots": [], "edges": []}
            ),
        })
    return {
        "run_id": run_id,
        "created_at": created_at,
        "previous_run_id": previous_run_id,
        "input_path": input_path,
        "input_hash": dataset.input_hash,
        "parameters": {
            "merge_threshold": merge_threshold,
            "support_floor": support_floor,
        },
        "lectures": lecture_reports,
        "statistics": _stats(merge_results, evaluation),
        "evaluation": evaluation,
    }


def _row_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {key: row[key] for key in row.keys()}


def _json_fields(row: sqlite3.Row, fields: list[str]) -> dict[str, Any]:
    result = _row_dict(row)
    for field in fields:
        key = field.replace("_json", "")
        if field in result and result[field]:
            try:
                result[key] = json.loads(result.pop(field))
            except json.JSONDecodeError:
                pass
    return result


def current_run_id(connection: sqlite3.Connection) -> str | None:
    row = connection.execute(
        "SELECT run_id FROM current_run LIMIT 1"
    ).fetchone()
    return row["run_id"] if row else None


def query_paragraph(
    connection: sqlite3.Connection,
    paragraph_id: str,
) -> dict[str, Any]:
    run_id = current_run_id(connection)
    if run_id is None:
        return {"error": "no completed current run"}
    paragraph = connection.execute(
        """
        SELECT * FROM paragraphs
        WHERE run_id = ? AND paragraph_id = ?
        """,
        (run_id, paragraph_id),
    ).fetchone()
    if paragraph is None:
        return {
            "run_id": run_id,
            "paragraph_id": paragraph_id,
            "error": "paragraph not found in current run",
        }
    assignment = connection.execute(
        """
        SELECT * FROM assignment_history
        WHERE run_id = ? AND paragraph_id = ? AND is_active = 1
        """,
        (run_id, paragraph_id),
    ).fetchone()
    group_id = assignment["group_id"] if assignment else None
    group = None
    members: list[dict[str, Any]] = []
    differences: list[dict[str, Any]] = []
    lineage: list[dict[str, Any]] = []
    if group_id:
        group_row = connection.execute(
            "SELECT * FROM groups WHERE run_id = ? AND group_id = ?",
            (run_id, group_id),
        ).fetchone()
        if group_row:
            group = _json_fields(group_row, [
                "score_breakdown_json", "reasons_json", "evidence_json",
                "counterpart_group_ids_json",
            ])
        member_rows = connection.execute(
            """
            SELECT * FROM group_members
            WHERE run_id = ? AND group_id = ?
            ORDER BY version_id, order_no
            """,
            (run_id, group_id),
        ).fetchall()
        members = [_row_dict(row) for row in member_rows]
        difference_rows = connection.execute(
            "SELECT * FROM differences WHERE run_id = ? AND group_id = ?",
            (run_id, group_id),
        ).fetchall()
        differences = [
            _json_fields(row, ["evidence_json"]) for row in difference_rows
        ]
        lineage_rows = connection.execute(
            """
            SELECT * FROM lineage_snapshots
            WHERE run_id = ? AND group_id = ?
            ORDER BY revision_no
            """,
            (run_id, group_id),
        ).fetchall()
        lineage = [
            _json_fields(row, [
                "paragraph_ids_json", "orders_json", "evidence_json"
            ])
            for row in lineage_rows
        ]
    formulas = connection.execute(
        """
        SELECT * FROM formulas
        WHERE run_id = ? AND paragraph_id = ?
        ORDER BY order_no
        """,
        (run_id, paragraph_id),
    ).fetchall()
    formula_records = [
        _json_fields(row, [
            "signature_parts_json", "ast_json", "literal_values_json",
            "anomalies_json",
        ])
        for row in formulas
    ]
    steps = connection.execute(
        """
        SELECT * FROM steps
        WHERE run_id = ? AND paragraph_id = ?
        ORDER BY step_index
        """,
        (run_id, paragraph_id),
    ).fetchall()
    step_records = [
        _json_fields(row, ["tokens_json", "formula_ids_json", "anomalies_json"])
        for row in steps
    ]
    candidates = connection.execute(
        """
        SELECT * FROM candidate_pairs
        WHERE run_id = ?
          AND (left_paragraph_id = ? OR right_paragraph_id = ?)
        ORDER BY score DESC
        """,
        (run_id, paragraph_id, paragraph_id),
    ).fetchall()
    candidate_records = [
        _json_fields(row, [
            "components_json", "reasons_json", "conflict_reasons_json"
        ])
        for row in candidates
    ]
    for record in candidate_records:
        alignments = connection.execute(
            """
            SELECT * FROM step_alignments
            WHERE run_id = ? AND pair_id = ?
            ORDER BY left_step_index
            """,
            (run_id, record["pair_id"]),
        ).fetchall()
        record["step_alignments"] = [_row_dict(row) for row in alignments]
    anomalies = connection.execute(
        """
        SELECT * FROM anomalies
        WHERE run_id = ? AND (paragraph_id = ? OR formula_id IN (
            SELECT formula_id FROM formulas
            WHERE run_id = ? AND paragraph_id = ?
        ))
        ORDER BY severity, anomaly_type
        """,
        (run_id, paragraph_id, run_id, paragraph_id),
    ).fetchall()
    return {
        "run_id": run_id,
        "paragraph": _json_fields(paragraph, ["tokens_json", "anomalies_json"]),
        "assignment_history_current": _row_dict(assignment) if assignment else None,
        "group": group,
        "group_members": members,
        "differences": differences,
        "lineage": lineage,
        "formulas": formula_records,
        "steps": step_records,
        "candidate_pairs": candidate_records,
        "anomalies": [_json_fields(row, ["detail_json"]) for row in anomalies],
    }


def query_group(connection: sqlite3.Connection, group_id: str) -> dict[str, Any]:
    run_id = current_run_id(connection)
    if run_id is None:
        return {"error": "no completed current run"}
    group_row = connection.execute(
        "SELECT * FROM groups WHERE run_id = ? AND group_id = ?",
        (run_id, group_id),
    ).fetchone()
    if group_row is None:
        return {"run_id": run_id, "group_id": group_id,
                "error": "group not found in current run"}
    result = _json_fields(group_row, [
        "score_breakdown_json", "reasons_json", "evidence_json",
        "counterpart_group_ids_json",
    ])
    result["members"] = [
        _row_dict(row) for row in connection.execute(
            """
            SELECT * FROM group_members
            WHERE run_id = ? AND group_id = ?
            ORDER BY version_id, order_no
            """,
            (run_id, group_id),
        ).fetchall()
    ]
    result["differences"] = [
        _json_fields(row, ["evidence_json"])
        for row in connection.execute(
            """
            SELECT * FROM differences WHERE run_id = ? AND group_id = ?
            """,
            (run_id, group_id),
        ).fetchall()
    ]
    result["lineage"] = [
        _json_fields(row, ["paragraph_ids_json", "orders_json", "evidence_json"])
        for row in connection.execute(
            """
            SELECT * FROM lineage_snapshots
            WHERE run_id = ? AND group_id = ?
            ORDER BY revision_no
            """,
            (run_id, group_id),
        ).fetchall()
    ]
    result["lineage_edges"] = [
        _json_fields(row, [
            "from_paragraph_ids_json", "to_paragraph_ids_json", "evidence_json"
        ])
        for row in connection.execute(
            """
            SELECT * FROM lineage_edges
            WHERE run_id = ? AND group_id = ?
            ORDER BY from_version, to_version
            """,
            (run_id, group_id),
        ).fetchall()
    ]
    return result


def query_conflicts(connection: sqlite3.Connection) -> dict[str, Any]:
    run_id = current_run_id(connection)
    if run_id is None:
        return {"error": "no completed current run"}
    rows = connection.execute(
        "SELECT * FROM review_conflicts WHERE run_id = ? ORDER BY raw_score DESC",
        (run_id,),
    ).fetchall()
    return {
        "run_id": run_id,
        "count": len(rows),
        "items": [
            _json_fields(row, ["reasons_json"]) for row in rows
        ],
    }


def query_low_confidence(connection: sqlite3.Connection) -> dict[str, Any]:
    run_id = current_run_id(connection)
    if run_id is None:
        return {"error": "no completed current run"}
    rows = connection.execute(
        "SELECT * FROM low_confidence WHERE run_id = ? ORDER BY score",
        (run_id,),
    ).fetchall()
    return {
        "run_id": run_id,
        "count": len(rows),
        "items": [
            _json_fields(row, ["reason_json"]) for row in rows
        ],
    }


def query_stats(connection: sqlite3.Connection) -> dict[str, Any]:
    run_id = current_run_id(connection)
    if run_id is None:
        return {"error": "no completed current run"}
    group_counts = {
        row["difference_type"]: row["count"]
        for row in connection.execute(
            """
            SELECT difference_type, COUNT(*) AS count
            FROM groups WHERE run_id = ?
            GROUP BY difference_type ORDER BY difference_type
            """,
            (run_id,),
        ).fetchall()
    }
    anomaly_counts = {
        row["anomaly_type"]: row["count"]
        for row in connection.execute(
            """
            SELECT anomaly_type, COUNT(*) AS count
            FROM anomalies WHERE run_id = ?
            GROUP BY anomaly_type ORDER BY anomaly_type
            """,
            (run_id,),
        ).fetchall()
    }
    conflict_count = connection.execute(
        "SELECT COUNT(*) AS count FROM review_conflicts WHERE run_id = ?",
        (run_id,),
    ).fetchone()["count"]
    low_count = connection.execute(
        "SELECT COUNT(*) AS count FROM low_confidence WHERE run_id = ?",
        (run_id,),
    ).fetchone()["count"]
    evaluation_row = connection.execute(
        "SELECT * FROM evaluation_summary WHERE run_id = ?", (run_id,)
    ).fetchone()
    return {
        "run_id": run_id,
        "group_difference_counts": group_counts,
        "conflict_pair_count": conflict_count,
        "low_confidence_count": low_count,
        "anomaly_counts": anomaly_counts,
        "evaluation": (
            _json_fields(evaluation_row, ["detail_json"]) if evaluation_row else None
        ),
    }


def query_assignment_history(
    connection: sqlite3.Connection,
    paragraph_id: str,
) -> dict[str, Any]:
    rows = connection.execute(
        """
        SELECT h.*, r.created_at AS run_created_at, r.is_current AS run_is_current
        FROM assignment_history h
        JOIN runs r ON r.run_id = h.run_id
        WHERE h.paragraph_id = ?
        ORDER BY h.assignment_version
        """,
        (paragraph_id,),
    ).fetchall()
    return {
        "paragraph_id": paragraph_id,
        "assignments": [_row_dict(row) for row in rows],
        "note": (
            "Only active assignment from the current run is returned by "
            "query_paragraph; this history endpoint shows superseded conclusions."
        ),
    }
