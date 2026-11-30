"""Fixed configuration for the RUL pipeline.

All values have deterministic defaults so that two runs with the same
seed produce byte-identical outputs.
"""
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Config:
    seed: int = 42
    # synthetic fleet
    n_units: int = 160
    t_obs_h: float = 26280.0          # observation horizon: 3 years in hours
    max_commission_h: float = 12000.0  # staggered commissioning window
    # windowing
    window_h: float = 720.0           # 30-day feature window
    stride_h: float = 360.0           # 15-day stride
    grid_step_h: float = 12.0         # unified resampling grid
    min_channel_samples: int = 5      # min raw samples per channel per window
    # targets
    quantiles: tuple = (0.1, 0.5, 0.9)
    # grouped split fractions over failed units (train / val / test)
    train_frac: float = 0.6
    val_frac: float = 0.2
    # gradient boosting hyper-parameters
    n_estimators: int = 300
    learning_rate: float = 0.05
    max_depth: int = 3
    # attribution
    top_k_attribution: int = 5
    n_driver_features: int = 8
    runtime_bin_edges: tuple = (0.0, 2000.0, 5000.0, 9000.0, 14000.0, float("inf"))
    float_fmt: str = "%.6f"
