"""全局配置：所有数值常量集中在此，保证程序可反复运行且结果确定。"""
from __future__ import annotations

import os
from pathlib import Path

# ---------------------------------------------------------------------------
# 路径
# ---------------------------------------------------------------------------
ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
PCM_DIR = DATA_DIR / "pcm"
OUTPUT_DIR = ROOT / "output"
MANIFEST_PATH = DATA_DIR / "corpus.json"
INVALID_ANNOTATIONS_PATH = DATA_DIR / "invalid_annotations.json"
SCENARIO_PATH = DATA_DIR / "scenario.json"

# ---------------------------------------------------------------------------
# 固定种子与音频格式（题面：固定整数种子生成的 16-bit PCM）
# ---------------------------------------------------------------------------
MASTER_SEED = 20261206
SAMPLE_RATE = 44100
BIT_DEPTH = 16
INT16_MIN = -32768
INT16_MAX = 32767
INT16_SCALE = 32768.0

SEGMENT_DURATION_S = 1.0
SEGMENT_N_SAMPLES = int(round(SAMPLE_RATE * SEGMENT_DURATION_S))  # 44100

# 条件标签（与题面四类声学条件一致）
COND_QUIET = "quiet_baseline"
COND_NOISE = "background_noise"
COND_REVERB = "reverb_tail"
COND_BURST = "burst_masking"
CONDITIONS = (COND_QUIET, COND_NOISE, COND_REVERB, COND_BURST)

# 探针样本（纯音掩蔽核对 / 静音-纯噪声复杂度区分）
PROBE_TONE = "probe_tone_1k"
PROBE_SILENCE = "probe_silence"
PROBE_NOISE = "probe_white_noise"
PROBES = (PROBE_TONE, PROBE_SILENCE, PROBE_NOISE)

# ---------------------------------------------------------------------------
# MDCT / 整数变换参数
#
# H = MDCT 系数个数 = 跳长；分析窗长 2H。
# 采用对称缩放 sqrt(2/H) 的 MDCT/IMDCT 约定：无量化时重建误差 ~1e-9，
# 且系数量化步长 q 与时域 LSB 量化噪声满足 RMSE ≈ q/sqrt(12)（增益≈1）。
# ---------------------------------------------------------------------------
MDCT_BINS = 512          # H
MDCT_WIN = 2 * MDCT_BINS  # 1024
MDCT_HOP = MDCT_BINS

# 量化步长候选梯（单位等价于 int16 LSB；全部为整数，量化/熵编码均为整数运算）
Q_LADDER = (1, 2, 3, 4, 6, 8, 12, 16, 24, 32, 48, 64, 96,
            128, 192, 256, 384, 512, 768, 1024, 1536, 2048)
Q_CAP_CALIBRATION_LADDER = (1, 2, 4, 8, 16, 32, 64, 128, 256, 512, 1024)

# Rice/Golomb 熵编码参数搜索范围
RICE_R_MAX = 16

# ---------------------------------------------------------------------------
# 临界频带（Zwicker 风格 Bark 边界，Hz，截止到 Nyquist 22050）
# ---------------------------------------------------------------------------
CRITICAL_EDGES_HZ = (
    20, 100, 200, 300, 400, 510, 630, 770, 920, 1080,
    1270, 1480, 1720, 2000, 2320, 2700, 3150, 3700, 4400,
    5300, 6400, 7700, 9500, 12000, 15500, 22050,
)

# ---------------------------------------------------------------------------
# 心理声学模型常量（显式、可解析复算；verify 用同一套公式独立重写）
#
# 电平标定：归一化浮点 RMS r 对应的“SPL 风格”电平
#     L_db = SPL_CALIB_DB + 20*log10(r)
# 即 int16 LSB RMS 为 r_lsb 时 L_db = SPL_CALIB_DB + 20*log10(r_lsb/32768)。
# 掩蔽阈值：
#     T[b] = max( Q(f_c[b]), max_m( L[m] + spread(z_b - z_m) - MASK_OFFSET_DB ) )
# spread 为 Bark 距离的线性衰减（向上/向下斜率不同）。
# ---------------------------------------------------------------------------
SPL_CALIB_DB = 100.0
MASK_OFFSET_DB = 8.0          # 纯音掩蔽偏移（掩蔽声与被掩蔽阈值之差）
SPREAD_UP_DB_PER_BARK = 12.0    # 掩蔽声 -> 更高频带（向上扩展）斜率
SPREAD_DOWN_DB_PER_BARK = 18.0   # 掩蔽声 -> 更低频带（向下扩展）斜率
QUIET_FLOOR_DB = 0.0
TONE_TOL_DB = 2.0            # 纯音掩蔽阈值核对容差（dB）

# 质量评分参数
QUALITY_CELL_K_DB = 12.0     # NMR 每 12 dB 超额对应 exp(-1) 惩罚
QUALITY_T0_LSB = 1.0         # 掩蔽幅度下限（LSB RMS），防止除零
QUALITY_SENS_WEIGHT = 0.5    # 敏感区间局部评分在总分中的权重
Q_CAP_MARGIN = 0.02          # 标定 q_cap 时相对质量下限预留的余量

# 敏感区间平滑量化
SENS_Q_FACTOR = 0.5          # 区间内有效步长 = 名义步长 * 该因子（更细）
SENS_TRANSITION_MS = 25.0    # 区间两侧重叠窗过渡宽度（毫秒）
SENS_TRANSITION_SAMPLES = int(round(SENS_TRANSITION_MS / 1000.0 * SAMPLE_RATE))

# STFT 质量/感知熵帧参数
STFT_WIN = 2048
STFT_HOP = 512

# ---------------------------------------------------------------------------
# 预算与质量下限（实验室给定输入；generate 时写入 data/scenario.json）
# 数值在标定脚本中调整，使场景既可行又能暴露条件差异。
# ---------------------------------------------------------------------------
TOTAL_BUDGET_BITS = 820_000          # 8 个 1s 刺激段共享的总码率预算（比特，约 102.5 kbps 聚合）
BUDGET_EVENT_FACTOR = 0.90          # 预算修改事件：预算下调 10%
STRESS_BUDGET_BITS = 650_000        # 压力诊断预算：刻意偏紧，用于演示不达标归因与平滑修复

# 每段最低感知质量下限（0~1，与 quality.score 同量纲）
QUALITY_FLOORS = {
    "seg_01_quiet_a": 0.80,
    "seg_02_quiet_b": 0.80,
    "seg_03_noise_a": 0.78,
    "seg_04_noise_b": 0.78,
    "seg_05_reverb_a": 0.80,
    "seg_06_reverb_b": 0.80,
    "seg_07_burst_a": 0.82,
    "seg_08_burst_b": 0.82,
}

# 事件场景中对标注/标签的确定性修改（只作用于事件工作副本，不改原始语料）
ANNOTATION_EVENT_SEG = "seg_07_burst_a"
ANNOTATION_EVENT_ADD = {
    "id": "ann_evt_ext",
    "start": 26_000,
    "end": 27_600,
    "kind": "pulse",
    "note": "事件修正：补标突发掩蔽下的脉冲残留区间",
}
LABEL_EVENT_SEG = "seg_02_quiet_b"
LABEL_EVENT_NEW = COND_NOISE
BUDGET_EVENT_NEW = int(round(TOTAL_BUDGET_BITS * BUDGET_EVENT_FACTOR))
OVERLAP_ANNOTATION_SEG = "seg_01_quiet_a"
OVERLAP_BUDGET_NEW = int(round(TOTAL_BUDGET_BITS * 0.95))

# 事件处理的确定性顺序优先级（数值小者先处理）：
# 本地标签/标注修改先落地，全局预算修改最后触发一次全局重分配。
EVENT_ORDER = {"label_change": 0, "annotation_change": 1, "budget_change": 2}

# 输出文件
ACCOUNTS_PATH = OUTPUT_DIR / "accounts.json"
ACCOUNTS_RECOMMENDED_PATH = OUTPUT_DIR / "accounts_recommended.json"
VALIDATION_PATH = OUTPUT_DIR / "validation_report.json"
PSYCHO_PATH = OUTPUT_DIR / "psycho_report.json"
QUALITY_PATH = OUTPUT_DIR / "quality_report.json"
SENSITIVE_PATH = OUTPUT_DIR / "sensitive_report.json"
VIEW_JSON_PATH = OUTPUT_DIR / "query_view.json"
VIEW_CSV_PATH = OUTPUT_DIR / "query_view.csv"
EVENTS_PATH = OUTPUT_DIR / "events_report.json"
VERIFY_PATH = OUTPUT_DIR / "verify_report.json"
RECORDS_PATH = OUTPUT_DIR / "segment_records.json"
RD_TABLES_PATH = OUTPUT_DIR / "rd_tables.json"
BITSTREAM_DIR = OUTPUT_DIR / "bitstreams"
DECODED_DIR = OUTPUT_DIR / "decoded"


def ensure_dirs() -> None:
    """创建所有运行期目录。"""
    for path in (DATA_DIR, PCM_DIR, OUTPUT_DIR, BITSTREAM_DIR, DECODED_DIR):
        path.mkdir(parents=True, exist_ok=True)


def env_python() -> str:
    """返回推荐解释器提示（run.sh 使用）。"""
    venv_py = ROOT / ".venv" / "bin" / "python"
    return str(venv_py) if venv_py.exists() else "python3"


# 允许通过环境变量覆盖输出根目录（便于测试隔离）
if os.environ.get("ALAB_WORKDIR"):
    _w = Path(os.environ["ALAB_WORKDIR"]).resolve()
    DATA_DIR = _w / "data"
    PCM_DIR = DATA_DIR / "pcm"
    OUTPUT_DIR = _w / "output"
    MANIFEST_PATH = DATA_DIR / "corpus.json"
    INVALID_ANNOTATIONS_PATH = DATA_DIR / "invalid_annotations.json"
    SCENARIO_PATH = DATA_DIR / "scenario.json"
    ACCOUNTS_PATH = OUTPUT_DIR / "accounts.json"
    ACCOUNTS_RECOMMENDED_PATH = OUTPUT_DIR / "accounts_recommended.json"
    VALIDATION_PATH = OUTPUT_DIR / "validation_report.json"
    PSYCHO_PATH = OUTPUT_DIR / "psycho_report.json"
    QUALITY_PATH = OUTPUT_DIR / "quality_report.json"
    SENSITIVE_PATH = OUTPUT_DIR / "sensitive_report.json"
    VIEW_JSON_PATH = OUTPUT_DIR / "query_view.json"
    VIEW_CSV_PATH = OUTPUT_DIR / "query_view.csv"
    EVENTS_PATH = OUTPUT_DIR / "events_report.json"
    VERIFY_PATH = OUTPUT_DIR / "verify_report.json"
    RECORDS_PATH = OUTPUT_DIR / "segment_records.json"
    RD_TABLES_PATH = OUTPUT_DIR / "rd_tables.json"
    BITSTREAM_DIR = OUTPUT_DIR / "bitstreams"
    DECODED_DIR = OUTPUT_DIR / "decoded"
