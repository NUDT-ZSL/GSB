"""光学系统配置、参数校验与容差声明。"""
from __future__ import annotations

import json
from dataclasses import dataclass, field, asdict

from .errors import E_PARA, MirrorInspectError

JITTER_STRATEGIES = ("none", "uniform", "stratified")


@dataclass
class OpticalConfig:
    seed: int = 42
    mirror_id: str = "MIRROR-001"
    aperture: float = 1.0            # 口径 (m)
    focal_length: float = 4.0        # 焦距 (m)
    wavelength: float = 632.8e-9     # 波长 (m)
    grid_size: int = 513             # 面形网格 N x N
    field_angles: tuple = (0.0, 5e-4, 1e-3)  # 视场角 (rad)
    rays_per_field: int = 441        # 每视场光线采样数
    jitter: str = "stratified"       # 采样抖动策略
    zernike_terms: int = 15          # 泽尼克拟合项数
    entrance_z: float = 0.5          # 入瞳面高度 (m)
    n_blocks: int = 8                # 增量重算分块数（每维）
    phase_overflow: float = 1.0e7    # 相位累积溢出阈值 (rad)

    # ---- 派生量 ----
    @property
    def radius(self):
        return self.aperture / 2.0

    # ---- 容差声明：随波长与采样数变化 ----
    @property
    def opd_tol(self):
        """光程差容差 (m)：网格双线性插值误差随网格数平方下降。"""
        return self.wavelength * (0.02 + 400.0 / float(self.grid_size) ** 2)

    @property
    def zernike_tol(self):
        """低阶泽尼克系数容差 (m)。"""
        return self.wavelength * (0.02 + 100.0 / float(self.grid_size) ** 2)

    @property
    def fit_residual_tol(self):
        """泽尼克拟合残差 RMS 容差 (m)。"""
        return self.wavelength * 0.05

    @property
    def strehl_tol(self):
        return 0.05

    def snapshot(self):
        d = asdict(self)
        d["field_angles"] = list(self.field_angles)
        d["tolerances"] = {
            "opd_tol": self.opd_tol,
            "zernike_tol": self.zernike_tol,
            "fit_residual_tol": self.fit_residual_tol,
            "strehl_tol": self.strehl_tol,
        }
        return d

    def to_json(self):
        return json.dumps(self.snapshot(), sort_keys=True)


def validate_config(cfg: OpticalConfig):
    """输入端参数注入验证，非法值抛 E_PARA 并附参数快照。"""
    problems = []

    def check(cond, msg):
        if not cond:
            problems.append(msg)

    check(isinstance(cfg.seed, int) and 0 <= cfg.seed < 2 ** 31,
          f"seed 越界: {cfg.seed!r}")
    check(isinstance(cfg.grid_size, int) and 9 <= cfg.grid_size <= 4097,
          f"grid_size 越界 [9,4097]: {cfg.grid_size!r}")
    check(0.01 <= cfg.aperture <= 50.0, f"aperture 越界 [0.01,50]: {cfg.aperture}")
    check(0.05 <= cfg.focal_length <= 1e3,
          f"focal_length 越界 [0.05,1000]: {cfg.focal_length}")
    check(cfg.focal_length / cfg.aperture >= 0.5,
          f"F 数过小 (<0.5): {cfg.focal_length / cfg.aperture:.3f}")
    check(1e-7 <= cfg.wavelength <= 3e-6,
          f"wavelength 越界 [100nm,3000nm]: {cfg.wavelength}")
    check(isinstance(cfg.rays_per_field, int) and 4 <= cfg.rays_per_field <= 20000,
          f"rays_per_field 越界 [4,20000]: {cfg.rays_per_field!r}")
    check(cfg.jitter in JITTER_STRATEGIES,
          f"jitter 策略非法: {cfg.jitter!r} (允许 {JITTER_STRATEGIES})")
    check(len(cfg.field_angles) >= 1, "至少需要一个视场角")
    check(all(abs(a) <= 0.1 for a in cfg.field_angles),
          f"视场角越界 (|theta|<=0.1rad): {list(cfg.field_angles)}")
    check(4 <= cfg.zernike_terms <= 15, f"zernike_terms 越界 [4,15]: {cfg.zernike_terms}")
    check(cfg.entrance_z > 0, f"entrance_z 必须为正: {cfg.entrance_z}")
    check(1 <= cfg.n_blocks <= 64, f"n_blocks 越界 [1,64]: {cfg.n_blocks}")

    if problems:
        raise MirrorInspectError(
            E_PARA,
            "参数校验失败: " + "; ".join(problems),
            context={"snapshot": cfg.snapshot(), "problems": problems},
        )
