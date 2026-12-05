from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT_ROOT = REPO_ROOT / "outputs"
DEFAULT_SEED = 20261206


@dataclass(frozen=True)
class Config:
    """全局固定参数；所有算法只依赖这些参数与本地数组。"""

    seed: int = DEFAULT_SEED
    fps: int = 25
    width: int = 160
    height: int = 120
    n_frames: int = 200
    audio_sr: int = 44100
    n_channels: int = 4

    # 摄像机/屏幕标定：水平视场角与观看距离（米）。
    hfov_deg: float = 60.0
    screen_distance_m: float = 1.0

    # 帧差提取
    diff_threshold: int = 14
    noise_amplitude: int = 4

    # 方位分箱与跳变
    bin_count: int = 24
    jump_delta_deg: float = 25.0

    # 遮挡判定
    occl_ratio_frame: float = 0.10
    occl_alert_ratio: float = 0.15
    occl_mark_min_frames: int = 6
    occl_strong_ratio: float = 0.35
    occl_strong_frames: int = 8

    # 校验容差
    gain_tol: float = 1e-9
    angle_tol_deg: float = 1e-8
    energy_tol_rel: float = 1e-10
    gt_center_tol_px: float = 2.0
    gt_iou_pass: float = 0.95

    # 球面距离衰减
    r_ref_m: float = 1.0
    r_min_m: float = 0.3

    # 四声道布局：FL / FR / RL / RR，方位角以“正前方为 0、向右为正”。
    channel_names: tuple[str, ...] = ("FL", "FR", "RL", "RR")
    speaker_az_deg: tuple[float, ...] = (-45.0, 45.0, -135.0, 135.0)

    attack_s: float = 0.04
    release_s: float = 0.08

    def frame_time(self, frame_index: int) -> float:
        return frame_index / self.fps

    @property
    def duration_s(self) -> float:
        return self.n_frames / self.fps
