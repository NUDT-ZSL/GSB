"""管线的确定性常量与可校验配置。

所有阈值配置都带版本号并写入 SQLite；回读时若版本与当前不一致，
会显式标记旧结论所依据的阈值版本，避免把旧判定当作当前依据。
"""

from dataclasses import dataclass, field

from .errors import E_PARAM_OUT_OF_RANGE, E_THRESHOLD_MISSING_ZONE, PipelineError

#: 样本统一尺寸（高、宽），均为块尺寸的整数倍
IMAGE_HEIGHT = 240
IMAGE_WIDTH = 320
#: 声明位深（每通道）
BITS_PER_CHANNEL = 8
#: 分块尺寸（JPEG 块与 PSNR/SSIM 分块一致）
BLOCK_SIZE = 8

#: 分区标识（mask 中的整数取值）
ZONE_NONE = 0
ZONE_FACE = 1
ZONE_DARK_GRADIENT = 2
ZONE_FINE_TEXTURE = 3
ZONE_EDGE = 4
ZONE_NEUTRAL = 5

ZONE_NAMES = {
    ZONE_FACE: "face",
    ZONE_DARK_GRADIENT: "dark_gradient",
    ZONE_FINE_TEXTURE: "fine_texture",
    ZONE_EDGE: "edge",
    ZONE_NEUTRAL: "neutral",
}

#: 参与画质阈值裁定的分区（中性灰块仅用于校正估计）
GRADED_ZONES = (ZONE_FACE, ZONE_DARK_GRADIENT, ZONE_FINE_TEXTURE, ZONE_EDGE)

#: 支持的编码格式
FORMAT_JPEG = "JPEG"
FORMAT_PNG = "PNG"
FORMAT_WEBP = "WEBP"
SUPPORTED_FORMATS = (FORMAT_JPEG, FORMAT_PNG, FORMAT_WEBP)

#: 合法参数范围
QUALITY_MIN = 0
QUALITY_MAX = 100
PNG_LEVEL_MIN = 0
PNG_LEVEL_MAX = 9


@dataclass(frozen=True)
class EncodingCandidate:
    """一条编码候选：格式 + Pillow 质量参数 + 额外选项。"""

    combo_id: str
    fmt: str
    quality: int
    lossless: bool = False

    def as_label(self) -> str:
        if self.fmt == FORMAT_PNG:
            return "%s_level%d" % (self.fmt.lower(), self.quality)
        kind = "lossless" if self.lossless else "lossy"
        return "%s_%s_q%d" % (self.fmt.lower(), kind, self.quality)


#: 候选编码表（含 PNG 无损参照基准）
DEFAULT_CANDIDATES = (
    EncodingCandidate("jpeg_q95", FORMAT_JPEG, 95),
    EncodingCandidate("jpeg_q80", FORMAT_JPEG, 80),
    EncodingCandidate("jpeg_q60", FORMAT_JPEG, 60),
    EncodingCandidate("jpeg_q40", FORMAT_JPEG, 40),
    EncodingCandidate("jpeg_q20", FORMAT_JPEG, 20),
    EncodingCandidate("png_l6", FORMAT_PNG, 6),
    EncodingCandidate("webp_q95", FORMAT_WEBP, 95),
    EncodingCandidate("webp_q80", FORMAT_WEBP, 80),
    EncodingCandidate("webp_q60", FORMAT_WEBP, 60),
    EncodingCandidate("webp_q40", FORMAT_WEBP, 40),
    EncodingCandidate("webp_q20", FORMAT_WEBP, 20),
    EncodingCandidate("webp_ll_q100", FORMAT_WEBP, 100, lossless=True),
)


def validate_candidate(candidate: EncodingCandidate) -> None:
    """校验单条候选参数，越界抛出 E_PARAM_OUT_OF_RANGE。"""
    if candidate.fmt not in SUPPORTED_FORMATS:
        raise PipelineError(
            E_PARAM_OUT_OF_RANGE,
            "不支持的编码格式 %r，允许: %s" % (candidate.fmt, ",".join(SUPPORTED_FORMATS)),
        )
    if candidate.fmt == FORMAT_PNG:
        if not (PNG_LEVEL_MIN <= candidate.quality <= PNG_LEVEL_MAX):
            raise PipelineError(
                E_PARAM_OUT_OF_RANGE,
                "PNG 压缩级别 %d 超出 [%d,%d]"
                % (candidate.quality, PNG_LEVEL_MIN, PNG_LEVEL_MAX),
            )
    else:
        if not (QUALITY_MIN < candidate.quality <= QUALITY_MAX):
            raise PipelineError(
                E_PARAM_OUT_OF_RANGE,
                "%s quality=%d 超出 (0,100]" % (candidate.fmt, candidate.quality),
            )


@dataclass(frozen=True)
class ZoneRule:
    """单个分区的画质阈值：分块 PSNR 最小值与分块 SSIM 最小值。"""

    min_block_psnr: float
    min_block_ssim: float


@dataclass(frozen=True)
class PurposeThresholds:
    """一种用途（归档/发布）下各分区的阈值集合。"""

    purpose: str
    rules: dict


@dataclass(frozen=True)
class ThresholdConfig:
    """带版本号的完整阈值配置。"""

    version: str
    purposes: dict = field(default_factory=dict)

    def validate(self) -> None:
        """确认每个用途都覆盖全部受裁定分区，否则 E_THRESHOLD_MISSING_ZONE。"""
        if not self.version:
            raise PipelineError(E_THRESHOLD_MISSING_ZONE, "阈值配置缺少版本号")
        for purpose, purpose_cfg in self.purposes.items():
            for zone in GRADED_ZONES:
                if zone not in purpose_cfg.rules:
                    raise PipelineError(
                        E_THRESHOLD_MISSING_ZONE,
                        "阈值配置 %s/%s 缺少分区 %s"
                        % (self.version, purpose, ZONE_NAMES.get(zone, zone)),
                    )


#: 当前阈值版本（修改阈值时必须提升版本号）
THRESHOLD_VERSION = "v2026.1"


def default_thresholds() -> ThresholdConfig:
    """归档用途阈值更严格，发布用途相对宽松。"""
    archive = PurposeThresholds(
        "archive",
        {
            ZONE_FACE: ZoneRule(40.0, 0.97),
            ZONE_DARK_GRADIENT: ZoneRule(36.0, 0.94),
            ZONE_FINE_TEXTURE: ZoneRule(36.0, 0.94),
            ZONE_EDGE: ZoneRule(38.0, 0.95),
        },
    )
    publish = PurposeThresholds(
        "publish",
        {
            ZONE_FACE: ZoneRule(33.0, 0.90),
            ZONE_DARK_GRADIENT: ZoneRule(30.0, 0.85),
            ZONE_FINE_TEXTURE: ZoneRule(30.0, 0.85),
            ZONE_EDGE: ZoneRule(32.0, 0.88),
        },
    )
    config = ThresholdConfig(THRESHOLD_VERSION, {"archive": archive, "publish": publish})
    config.validate()
    return config
