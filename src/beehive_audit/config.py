"""固定配置与工作台路径。

所有影响判决/区间/清单的参数都集中在此，且随运行清单(manifest)落盘，
保证“同一固定种子与配置重复运行 -> 逐字段一致”。
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parents[2]
INPUT_DIR = ROOT_DIR / "input"
SCHEDULE_DIR = INPUT_DIR / "schedule"
SAMPLES_DIR = INPUT_DIR / "samples"
OUTPUT_DIR = ROOT_DIR / "output"


# 固定种子：生成脚本与任何随机过程只允许使用该种子派生的 Generator。
FIXED_SEED = 20261208

STATE_NEAR_ONLY = "near_only"
STATE_FAR_ONLY = "far_only"
STATE_DOUBLE = "double"
STATE_QUIET = "quiet"

ATTRIB_BOX = "hive_activity"          # 箱内活动：必须开箱查看
ATTRIB_ECHO = "external_echo_leak"    # 外部回声泄漏：可排除
ATTRIB_UNCERTAIN = "uncertain"        # 证据不足：人工复核


@dataclass(frozen=True)
class AuditConfig:
    # ---- 复现与采样 ----
    seed: int = FIXED_SEED
    sample_rate: int = 8000
    duration_sec: float = 20.0

    # ---- 分帧加窗（固定帧长/帧移）----
    frame_len: int = 256          # 32 ms @8kHz
    hop: int = 64                 # 8 ms 帧移，帧速率 125 fps
    window: str = "hann"

    # ---- 延迟搜索（采样点；1 采样 = 0.125 ms）----
    delay_search_min: int = 12     # 允许搜索下限 1.5 ms
    delay_search_max: int = 192    # 允许搜索上限 24 ms
    delay_scan_max: int = 320      # 诊断性宽扫描上限（用于识别越界峰）
    delay_conf_min: float = 0.50   # 归一化互相关峰值置信度接受门限
    delay_prominence_min: float = 0.04
    delay_outside_margin: float = 0.05   # 宽扫描域外峰需比允许域最优峰高这么多才判越界
    delay_tol_samples: int = 2     # 延迟估计与真值的容差

    # ---- 能量门限（均为按窗能量归一化后的 RMS，量级与合成信号标定）----
    far_rms_floor: float = 0.015   # 远端放音活跃 RMS 下限（数字静音为 0，环境噪声 ~0.008）
    near_rms_floor: float = 0.020  # 近端活跃 RMS 下限
    resid_local_rms: float = 0.012  # 自适应残差中“本地声”的绝对下限
    near_activity_rms: float = 0.040  # 归属规则1：近端单讲能量超门限
    weak_local_rms: float = 0.030  # 归属规则2：近端本地成分弱

    # ---- 状态判决多线索 ----
    ratio_local_db: float = -1.5   # 近/远能量比高于此值 => 近端能量超出纯回声预期
    erle_far_db: float = 6.0       # 残差衰减达到此值 => 回声被模型充分解释
    erle_weak_db: float = 2.0       # 低于此值 => 残差中存在未建模成分
    resid_corr_high: float = 0.45  # 残差-远端归一化相关高门限（回声未消净）
    near_far_corr_high: float = 0.80
    delay_consistency_min: float = 0.75
    delay_consistency_tol: int = 4
    freeze_jump_min_samples: int = 24  # 冻结期延迟跳变确认门限（3ms，低于视为估计抖动）

    # ---- NLMS 自适应滤波器 ----
    # 延迟已由逐帧互相关对齐到主路径；合成回声为纯延迟+恒定耦合，
    # 故自适应级采用单抽头 NLMS（自适应耦合增益），避免窄带提示音下
    # 多抽头拟合相位、在音符切换时产生伪残差。真实弥散路径可增大该值。
    nlms_len: int = 1
    nlms_mu: float = 0.15          # 样本级 NLMS 步长（配合正则化，快速且不尖峰）
    nlms_eps: float = 1e-3         # 功率正则化，抑制过零点附近的大步长
    recovery_frames: int = 12      # 冻结解除后受控恢复帧数（96 ms）
    recovery_mu_factor: float = 0.25  # 恢复期步长 = mu * factor

    # ---- 双向滞后与区间聚合 ----
    enter_confirm_frames: int = 2  # 进入双讲需连续原始双讲帧数
    exit_confirm_frames: int = 4    # 退出双讲需连续非双讲帧数（退出滞后更长）
    min_double_duration_sec: float = 0.16  # 最短双讲持续 160 ms => 20 帧
    max_gap_frames: int = 16       # 最大允许间断 16 帧 = 128 ms
    segment_merge_gap_frames: int = 8      # 归属片段合并短静音间隔
    min_segment_frames: int = 2

    # ---- 验收容差 ----
    boundary_tol_frames: int = 4   # 区间边界与真值允许偏差（4 帧 = 32 ms）
    coupling_tol_rel: float = 0.15
    frame_accuracy_min: float = 0.95
    attribution_agreement_min: float = 1.0

    def to_dict(self) -> dict:
        return asdict(self)

    @property
    def min_double_frames(self) -> int:
        return math.ceil(self.min_double_duration_sec * self.sample_rate / self.hop)

    @property
    def boundary_tol_samples(self) -> int:
        return self.boundary_tol_frames * self.hop

    @property
    def n_frames(self) -> int:
        n = int(self.duration_sec * self.sample_rate)
        return 1 + (n - self.frame_len) // self.hop

DEFAULT_CONFIG = AuditConfig()
