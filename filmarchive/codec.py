"""JPEG / PNG / WebP 候选编解码与逐组合指标计算。"""

import io
from dataclasses import dataclass

import numpy as np
from PIL import Image

from . import config as C
from .config import EncodingCandidate
from .errors import E_UNSUPPORTED_FORMAT, PipelineError
from .metrics import (
    block_psnr,
    block_ssim,
    block_zone_map,
    global_psnr,
    global_ssim,
    per_pixel_error,
    per_zone_scores,
)


def encode_decode(image, candidate: EncodingCandidate):
    """执行一次内存中的编码+解码往返，返回解码 uint8 图像与编码字节数。"""
    C.validate_candidate(candidate)
    pil_image = Image.fromarray(image, mode="RGB")
    buffer = io.BytesIO()

    if candidate.fmt == C.FORMAT_JPEG:
        pil_image.save(
            buffer,
            format="JPEG",
            quality=candidate.quality,
            subsampling=0,
            optimize=False,
        )
    elif candidate.fmt == C.FORMAT_PNG:
        pil_image.save(buffer, format="PNG", compress_level=candidate.quality, optimize=False)
    elif candidate.fmt == C.FORMAT_WEBP:
        pil_image.save(
            buffer,
            format="WEBP",
            quality=candidate.quality,
            lossless=bool(candidate.lossless),
            method=4,
        )
    else:
        raise PipelineError(
            E_UNSUPPORTED_FORMAT, "未知编码格式: %r" % candidate.fmt
        )

    payload_size = buffer.tell()
    buffer.seek(0)
    decoded = np.asarray(Image.open(buffer).convert("RGB"), dtype=np.uint8)
    return decoded, int(payload_size)


@dataclass
class ComboResult:
    """一条候选的全部可持久化指标。"""

    candidate: EncodingCandidate
    payload_bytes: int
    decoded: np.ndarray
    global_psnr: float
    global_ssim: float
    mae: float
    rmse: float
    channel_rmse: list
    psnr_blocks: np.ndarray
    ssim_blocks: np.ndarray
    zone_scores: dict
    error: dict

    def to_row(self, sample_name):
        row = {
            "sample": sample_name,
            "combo_id": self.candidate.combo_id,
            "label": self.candidate.as_label(),
            "format": self.candidate.fmt,
            "quality": self.candidate.quality,
            "lossless": int(self.candidate.lossless),
            "payload_bytes": self.payload_bytes,
            "global_psnr": self.global_psnr,
            "global_ssim": self.global_ssim,
            "mae": self.mae,
            "rmse": self.rmse,
        }
        for zone in C.GRADED_ZONES:
            name = C.ZONE_NAMES[zone]
            row["%s_min_psnr" % name] = self.zone_scores[zone]["min_psnr"]
            row["%s_mean_ssim" % name] = self.zone_scores[zone]["mean_ssim"]
            row["%s_blocks" % name] = self.zone_scores[zone]["block_count"]
        return row


def evaluate_candidate(image, mask, candidate):
    """对单条候选做编解码并计算全量指标。"""
    decoded, payload_bytes = encode_decode(image, candidate)
    error = per_pixel_error(image, decoded)
    psnr_blocks = block_psnr(image, decoded)
    ssim_blocks = block_ssim(image, decoded)
    block_zones = block_zone_map(mask)
    zone_scores = per_zone_scores(psnr_blocks, ssim_blocks, block_zones)
    return ComboResult(
        candidate=candidate,
        payload_bytes=payload_bytes,
        decoded=decoded,
        global_psnr=global_psnr(image, decoded),
        global_ssim=global_ssim(image, decoded),
        mae=error["mae"],
        rmse=error["rmse"],
        channel_rmse=error["channel_rmse"],
        psnr_blocks=psnr_blocks,
        ssim_blocks=ssim_blocks,
        zone_scores=zone_scores,
        error=error,
    )


def evaluate_all(image, mask, candidates=C.DEFAULT_CANDIDATES):
    """按候选表顺序执行全部组合。"""
    return [evaluate_candidate(image, mask, candidate) for candidate in candidates]
