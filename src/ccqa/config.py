"""集中管理音频处理、合成与流式分段的固定参数。

全部参数均为确定性常量，保证同一份输入在任意机器上得到可重复的结果。
"""

from __future__ import annotations

import os

# ---- 音频基础参数 -------------------------------------------------------
SAMPLE_RATE = 16000

# ---- 合成语音参数（人工构造音频专用） -----------------------------------
TOKEN_DURATION = 0.12          # 每个词（音素）时长，秒
TOKEN_GAP = 0.05               # 词内间隔，秒
TURN_GAP = 0.45                # 话轮之间的静音，秒
OVERLAP_GAP = 0.0              # 插话与被插话话轮之间无静音
FREQ_BASE = 520.0              # 词表特征频率起点，Hz（13 个 FFT bin）
FREQ_STEP = 80.0               # 相邻词间隔 2 个 FFT bin
SPEAKER_FREQ_SHIFT = 40.0      # 客户角色偏移 1 个 bin，候选频率互不重合
AGENT_F0 = 110.0               # 客服基频（载波），Hz
CUSTOMER_F0 = 185.0            # 客户基频（载波），Hz
F0_STEP = 75.0                 # 谐波间隔，Hz
TOKEN_AMPLITUDE = 0.6          # 特征音幅度
CARRIER_AMPLITUDE = 0.18       # 说话人载波幅度

# ---- VAD 参数（短时能量 + 过零率） --------------------------------------
FRAME_MS = 25.0
FRAME_HOP_MS = 10.0
ENERGY_NOISE_FLOOR = 5e-4      # 静音能量底噪阈值（合成底噪约 1.6e-5）
ZCR_LIMIT = 0.55               # 仅排除极端高频噪声，特征音本身过零率较高
MIN_SPEECH_MS = 120.0          # 最短语音段，短于该长度并入相邻段
MIN_SILENCE_MS = 300.0         # 最短切分静音，短于该长度不切断说话人段
VAD_PAD_MS = 60.0              # 语音段两端补偿，缓解边界能量爬升

# ---- 说话人嵌入与聚类 ---------------------------------------------------
EMBED_BAND_HZ = 600.0          # 嵌入向量只取该频率以下的对数谱（承载基频信息）
EMBED_EMAG_WEIGHT = 0.5        # 段内平均能量/过零率统计量权重

# ---- 转写解码 -----------------------------------------------------------
DECODE_ENERGY_RATIO = 2.5      # 特征音相对局部噪声的能量倍数阈值
DECODE_MIN_MAG = 0.05

# ---- 意图与低置信 -------------------------------------------------------
LOW_CONFIDENCE = 0.35          # 低于该置信度的意图标记为人工复核

# ---- 长通话流式处理 -----------------------------------------------------
LONG_CALL_SECONDS = float(
    os.environ.get("CCQA_LONG_CALL_SECONDS", "30")
)  # 超过该时长启用分段流式处理
STREAM_CHUNK_SECONDS = 10.0    # 每次加载的音频块长度

# ---- 角色名称 -----------------------------------------------------------
ROLE_AGENT = "客服"
ROLE_CUSTOMER = "客户"


def frame_len() -> int:
    return int(SAMPLE_RATE * FRAME_MS / 1000)


def hop_len() -> int:
    return int(SAMPLE_RATE * FRAME_HOP_MS / 1000)
