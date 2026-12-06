"""仓库内固定的样本目录与运行目录解析。"""
from __future__ import annotations

from pathlib import Path


def repo_root() -> Path:
    """返回仓库根目录（本文件位于 <root>/seis_archive/paths.py）。"""
    return Path(__file__).resolve().parent.parent


DEFAULT_SAMPLE_DIR: Path = repo_root() / "samples" / "demo"
DEFAULT_RUN_DIR: Path = repo_root() / "run" / "demo"

INPUT_DIRNAME = "input"
BLOCKS_DIRNAME = "blocks"
OUTPUTS_DIRNAME = "outputs"
FRAGMENTS_DIRNAME = "fragments"
BASELINE_DIRNAME = "baseline"
REPORTS_DIRNAME = "reports"

WAVEFORM_RECORDS_NAME = "waveform_records.json"
BLOCK_CONFIG_NAME = "block_config.json"
QUERIES_NAME = "queries.json"
INJECTIONS_NAME = "injections.json"
WAVEFORMS_NPZ_NAME = "waveforms.npz"
SAMPLE_MANIFEST_NAME = "sample_manifest.json"

ARCHIVE_MANIFEST_NAME = "archive_manifest.json"
BLOCK_INDEX_NAME = "block_index.json"
COMPRESSION_REPORT_NAME = "compression_report.json"
LOAD_REPORT_NAME = "load_report.json"
INJECTION_LOG_NAME = "injection_log.json"
QUERY_RESULTS_NAME = "query_results.json"
BASELINE_ACCOUNT_NAME = "baseline_account.json"
BASELINE_DECODED_NPZ_NAME = "decoded_blocks.npz"
VERIFY_REPORT_NAME = "verify_report.json"
RUN_REPORT_NAME = "REPORT.md"
LEDGER_NAME = "ledger.sqlite3"


def input_dir(sample_dir: Path | str) -> Path:
    return Path(sample_dir) / INPUT_DIRNAME


def blocks_dir(run_dir: Path | str) -> Path:
    return Path(run_dir) / BLOCKS_DIRNAME


def outputs_dir(run_dir: Path | str) -> Path:
    return Path(run_dir) / OUTPUTS_DIRNAME


def fragments_dir(run_dir: Path | str) -> Path:
    return outputs_dir(run_dir) / FRAGMENTS_DIRNAME


def baseline_dir(run_dir: Path | str) -> Path:
    return Path(run_dir) / BASELINE_DIRNAME


def reports_dir(run_dir: Path | str) -> Path:
    return Path(run_dir) / REPORTS_DIRNAME


def ledger_path(run_dir: Path | str) -> Path:
    return Path(run_dir) / LEDGER_NAME


def ensure_dir(path: Path | str) -> Path:
    path = Path(path)
    path.mkdir(parents=True, exist_ok=True)
    return path
