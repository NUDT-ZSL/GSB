"""全局声明：固定种子、业务策略、深度上限与验收阈值。

所有产物路径均相对仓库根目录解析；确定性产物文件中不写入绝对路径与时间戳，
保证相同种子与参数在不同工作目录重复运行时逐字节一致。
"""

from pathlib import Path

# ---- 固定整数种子（任务第 7 条） ----
GENERATOR_SEED = 20261209          # 主观测字节流生成种子
CHUNK_SEED_HALF_TAG = 20261210   # 方案二：半标签式随机小块
CHUNK_SEED_SEEDED = 20261211     # 方案五：固定随机种子切分
CHUNK_SEED_MID_MULTIBYTE = 20261214  # 方案三：多字节中间切分随机下刀
CHUNK_SEED_BURST_LARGE = 20261215    # 方案四：突发大块抖动
DEPTH_SAMPLE_SEED = 20261212     # 超限深度注入样本种子
PERF_SEED = 20261213              # 100MB 性能流种子

# ---- 业务声明策略（任务第 2 条要求与声明一致） ----
# 同一对象内“解码后键名”相同的多次出现，仅保留最后一次（last-wins，
# 与 RFC 8259 / Python json 默认 object_pairs_hook 后写覆盖语义一致）。
DUPLICATE_KEY_STRATEGY = "last_wins"
STRATEGY_BASIS = (
    "声明策略 last_wins：同一 JSON 对象内解码后键名（含转义还原与 UTF-8 "
    "多字节还原）相同的多次出现，按出现次序仅保留最后一次；"
    "此前各次出现标记 dropped 并记录原始键 token 字节区间与被哪个次序覆盖。"
)

# 嵌套深度上限：顶层观测对象自身深度记为 1，每进入一层对象/数组加 1。
# 超过该上限的顶层观测对象整体拒绝，给出起始字节与 DEPTH_EXCEEDED 类别，
# 并按字符串感知的括号匹配恢复到下一可信顶层对象。
MAX_NESTING_DEPTH = 8
DEPTH_ERROR_CATEGORY = "DEPTH_EXCEEDED"
TRUNCATED_KEY_CATEGORY = "TRUNCATED_KEY"
TRUNCATED_EOF_CATEGORY = "TRUNCATED_EOF"

# ---- 五类切分方案标识（顺序即验收矩阵顺序） ----
SCHEME_BYTEWISE = "bytewise"                # 方案一：逐字节
SCHEME_HALF_TAG_RANDOM = "half_tag_random"   # 方案二：半标签式随机小块
SCHEME_MID_MULTIBYTE = "mid_multibyte"       # 方案三：多字节字符中间切分
SCHEME_BURST_LARGE = "burst_large"           # 方案四：突发大块
SCHEME_SEEDED_RANDOM = "seeded_random"       # 方案五：固定随机种子切分

CHUNK_SCHEMES = (
    SCHEME_BYTEWISE,
    SCHEME_HALF_TAG_RANDOM,
    SCHEME_MID_MULTIBYTE,
    SCHEME_BURST_LARGE,
    SCHEME_SEEDED_RANDOM,
)

WHOLE_REFERENCE = "whole_reference"

# ---- 性能验收阈值（任务第 5 条） ----
PERF_MIN_BYTES = 100 * 1024 * 1024          # 不少于 100 MB（按 MiB 计）
PERF_TARGET_BYTES = 104 * 1024 * 1024       # 104 MiB，留足余量
THROUGHPUT_FLOOR_MBPS = 3.0
P95_LATENCY_LIMIT_MS = 20.0
MAX_LATENCY_LIMIT_MS = 50.0
PEAK_RSS_LIMIT_MB = 256.0
# 吞吐/内存互换条款：峰值 RSS 每比 256MB 少 32MB，吞吐下限放宽 0.5 MB/s。
RSS_TRADE_STEP_MB = 32.0
RSS_TRADE_RELAX_MBPS = 0.5

# ---- 目录与文件 ----
ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT_DIR / "data"
BOUNDARY_DIR = DATA_DIR / "boundary"
REPORT_DIR = ROOT_DIR / "reports"

MASTER_STREAM_PATH = DATA_DIR / "observations.bin"
MASTER_MANIFEST_PATH = DATA_DIR / "manifest.json"
CHUNK_PLAN_PATH = DATA_DIR / "chunk_plans.json"

REFERENCE_KEY_LEDGER_PATH = DATA_DIR / "ledger_whole_reference.jsonl"
REFERENCE_OBJECT_LEDGER_PATH = DATA_DIR / "object_ledger_whole_reference.jsonl"
DROP_RECORDS_PATH = DATA_DIR / "drop_records.jsonl"
ERROR_RECORDS_PATH = DATA_DIR / "error_records.jsonl"

DEPTH_STREAM_PATH = DATA_DIR / "depth_injection.bin"
DEPTH_MANIFEST_PATH = DATA_DIR / "depth_injection_manifest.json"

PERF_STREAM_PATH = DATA_DIR / "perf_stream.bin"
PERF_REPORT_PATH = REPORT_DIR / "perf_report.json"

CORRECTNESS_REPORT_PATH = REPORT_DIR / "correctness_report.json"
DEPTH_REPORT_PATH = REPORT_DIR / "depth_report.json"
BOUNDARY_REPORT_PATH = REPORT_DIR / "boundary_report.json"
REPRO_REPORT_PATH = REPORT_DIR / "repro_check.json"
ACCEPTANCE_REPORT_PATH = REPORT_DIR / "acceptance.json"
VERIFICATION_MD_PATH = REPORT_DIR / "verification_report.md"
ANALYST_TRACE_PATH = REPORT_DIR / "analyst_trace.md"


def ensure_dirs() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    BOUNDARY_DIR.mkdir(parents=True, exist_ok=True)
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
