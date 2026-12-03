"""统一日志：同时输出到控制台与 artifacts/logs/pipeline.log，便于本机反复执行后回看。"""

from __future__ import annotations

import logging

from . import config as C

_CONFIGURED = False


def get_logger(name: str = "am_transfer") -> logging.Logger:
    global _CONFIGURED
    logger = logging.getLogger(name)
    if not _CONFIGURED:
        C.LOG_DIR.mkdir(parents=True, exist_ok=True)
        logger.setLevel(logging.INFO)
        formatter = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s",
                                      datefmt="%Y-%m-%d %H:%M:%S")
        stream = logging.StreamHandler()
        stream.setFormatter(formatter)
        file_handler = logging.FileHandler(C.LOG_DIR / "pipeline.log", encoding="utf-8")
        file_handler.setFormatter(formatter)
        root = logging.getLogger("am_transfer")
        root.setLevel(logging.INFO)
        root.addHandler(stream)
        root.addHandler(file_handler)
        _CONFIGURED = True
    return logger.getChild(name.split(".")[-1]) if name != "am_transfer" else logger
