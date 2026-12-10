"""审计阈值与运行配置。

r1 / r2 的命名与业务要求保持一致：
- r1：输出绝对偏差（含窗口边界跳变、快照续推、相邻序列隔离）界限 1e-4；
- r2：输出与梯度相对参考的相对偏差界限 1e-3。
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class AuditConfig:
    # 数值界限
    r1_abs_tol: float = 1e-4
    r2_rel_tol: float = 1e-3
    snapshot_abs_tol: float = 1e-4
    # 资源界限
    memory_limit_mib: float = 768.0
    min_throughput_sps: float = 2000.0
    scale_growth_limit: float = 1.5
    scale_throughput_drop_limit: float = 0.30
    # 模型结构（参考与分段运行器共享同一份权重）
    input_channels: int = 3
    hidden_size: int = 64
    num_layers: int = 2
    # 声明覆盖的批大小与微批次数
    batch_sizes: tuple = (1, 4, 16)
    microbatches: tuple = (1, 2, 4)
    window_sizes: tuple = (8, 17, 64)
    torch_threads: int = 4
    seed: int = 20261210


DEFAULT_CONFIG = AuditConfig()
