"""SmokeEgress · 含烟尘疏散通道应急照明可达照度评估内核.

Fixed-seed corridor scene generation, patch form-factor matrix, diffuse
radiosity iteration, Beer-Lambert path transmittance integration,
smoke-attenuated illuminance synthesis, depth-sorted viewpoint compositing,
visibility / recommendation, incremental recompute and versioned snapshots.

Only depends on NumPy + the Python standard library; no network access.
"""

__version__ = "1.0.0"

# ---- machine-readable business error codes ----
E_OK = "E_OK"
E_GENERIC = "E_ERROR"
E_SCHEMA = "E_SCHEMA"            # 场景文件/面元划分结构与完整性错误
E_IO = "E_IO"                    # 文件读写错误
E_EXTINCTION = "E_EXTINCTION"   # 越界消光系数
E_POWER = "E_POWER"              # 非法光源功率
E_GEOMETRY = "E_GEOMETRY"       # 几何/形态因子求解错误
E_SNAP = "E_SNAP"                # 快照版本过期/不一致
E_ACCEPT = "E_ACCEPT"            # 验收核对未通过

# ---- process exit codes (aligned with the benchmark convention) ----
EXIT_OK = 0
EXIT_GENERIC = 1
EXIT_SCHEMA = 2
EXIT_IO = 3
EXIT_SNAPSHOT = 4
EXIT_ACCEPTANCE = 5
EXIT_EXTINCTION = 6
EXIT_POWER = 7
EXIT_GEOMETRY = 8

# ---- fixed seed / schema versions ----
MASTER_SEED = 20261203
SCENE_SCHEMA = "smoke-egress-scene/v1"
SNAPSHOT_SCHEMA = "smoke-egress-snapshot/v1"
CONFIG_SCHEMA = "smoke-egress-config/v1"

# ---- legal physical ranges (business validation) ----
BETA_MIN = 0.0          # 消光系数下限 1/m
BETA_MAX = 2.0          # 消光系数上限 1/m（超过即 E_EXTINCTION）
POWER_MIN_LM = 1.0      # 应急光源功率下限 lm（含）
POWER_MAX_LM = 5000.0   # 应急光源功率上限 lm（含）

# ---- default visibility criterion (GB 51309 疏散走道地面最低水平照度 1.0 lx) ----
DEFAULT_VIS_THRESHOLD_LUX = 1.0


def error_code_for_exception(exc: BaseException) -> str:
    return getattr(exc, "code", E_GENERIC)
