"""运行配置与阈值常量。"""

from __future__ import annotations

from dataclasses import dataclass, field, asdict

from .errors import InputError

TURBIDITY_MIN = 0.0
TURBIDITY_MAX = 5.0

# 形态偏差阈值（像素）：重定位关节与投影基准距离超过该值即列入超阈值清单
DEVIATION_THRESHOLD_PX = 6.0
# 相邻帧关节屏幕位移平滑阈值（像素）
SMOOTH_THRESHOLD_PX = 30.0
# 可见度阈值：帧平均透过率低于该值视为手势被淹没
VISIBILITY_THRESHOLD = 0.25
# 光学参考公式相对偏差容差
OPTICS_REL_TOL = 1e-6

GESTURES = ["ok", "thumbs_up", "point", "wave", "stop"]
JOINTS = [
    "wrist",
    "palm",
    "thumb_tip",
    "index_tip",
    "middle_tip",
    "ring_tip",
    "pinky_tip",
]
BONES = [
    ("wrist", "palm"),
    ("palm", "thumb_tip"),
    ("palm", "index_tip"),
    ("palm", "middle_tip"),
    ("palm", "ring_tip"),
    ("palm", "pinky_tip"),
]


@dataclass
class RunConfig:
    seed: int
    frames: int
    width: int
    height: int
    turbidity: float
    gesture: str = ""
    latent_dim: int = 16
    deviation_threshold: float = DEVIATION_THRESHOLD_PX
    smooth_threshold: float = SMOOTH_THRESHOLD_PX
    visibility_threshold: float = VISIBILITY_THRESHOLD
    optics_rel_tol: float = OPTICS_REL_TOL
    extra: dict = field(default_factory=dict)

    def validate(self) -> None:
        if not isinstance(self.seed, int):
            raise InputError("seed", "种子必须为整数")
        if self.frames <= 0:
            raise InputError("frames", f"帧数必须为正整数，得到 {self.frames}")
        if self.width <= 0 or self.height <= 0:
            raise InputError(
                "resolution", f"分辨率必须为正，得到 {self.width}x{self.height}"
            )
        if not (TURBIDITY_MIN <= self.turbidity <= TURBIDITY_MAX):
            raise InputError(
                "turbidity",
                f"浑浊度超出范围 [{TURBIDITY_MIN}, {TURBIDITY_MAX}]，得到 {self.turbidity}",
            )
        if self.gesture and self.gesture not in GESTURES:
            raise InputError(
                "gesture", f"未知手势类别 {self.gesture!r}，可选 {GESTURES}"
            )

    def to_dict(self) -> dict:
        return asdict(self)
