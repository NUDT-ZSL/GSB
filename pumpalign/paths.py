"""工作目录与标准产物路径。"""
from __future__ import annotations

import os
from pathlib import Path

WORKDIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("PUMPALIGN_DATA", str(WORKDIR / "data")))
AUDIO_DIR = DATA_DIR / "audio"
TRANSCRIPT_DIR = DATA_DIR / "transcripts"
GLOSSARY_PATH = DATA_DIR / "glossary" / "pump_terms.json"
ANNOTATION_DIR = DATA_DIR / "annotations"
FRAGMENT_AUDIO_DIR = ANNOTATION_DIR / "fragments"
TRUTH_DIR = DATA_DIR / "truth"
MANIFEST_PATH = DATA_DIR / "manifest.json"
DEVICE_EVENTS_PATH = DATA_DIR / "device_events.json"

OUTPUT_DIR = Path(os.environ.get("PUMPALIGN_OUT", str(WORKDIR / "outputs")))
PART_DIR = OUTPUT_DIR / "parts"
LEDGER_PATH = OUTPUT_DIR / "word_ledger.csv"
RECORDS_PATH = OUTPUT_DIR / "word_records.jsonl"
REVIEW_LIST_PATH = OUTPUT_DIR / "review_list.csv"
ANCHORS_PATH = OUTPUT_DIR / "reliable_keyword_anchors.csv"
TOKENIZATION_PATH = OUTPUT_DIR / "tokenization_check.json"
EVAL_REPORT_PATH = OUTPUT_DIR / "evaluation_report.json"
PERF_DIR = OUTPUT_DIR / "perf"
REMARKS_PATH = OUTPUT_DIR / "field_remarks.csv"
ROUNDTRIP_PATH = OUTPUT_DIR / "roundtrip_check.json"

ARTIFACT_DIR = Path(os.environ.get("PUMPALIGN_ART", str(WORKDIR / "artifacts")))
ACCEPTANCE_REPORT_PATH = ARTIFACT_DIR / "acceptance_report.json"


def ensure_dirs() -> None:
    for path in (
        DATA_DIR,
        AUDIO_DIR,
        TRANSCRIPT_DIR,
        GLOSSARY_PATH.parent,
        ANNOTATION_DIR,
        FRAGMENT_AUDIO_DIR,
        TRUTH_DIR,
        OUTPUT_DIR,
        PART_DIR,
        PERF_DIR,
        ARTIFACT_DIR,
    ):
        path.mkdir(parents=True, exist_ok=True)
