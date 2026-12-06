"""近岸断面浮游生物显微视野计数与密度统计组件（纯离线，NumPy + Pillow）。"""

__version__ = "1.0.0"

CLASS_KEYS = ("copepod", "cladoceran", "rotifer", "diatom")
CLASS_NAMES_ZH = {
    "copepod": "桡足类",
    "cladoceran": "枝角类",
    "rotifer": "轮虫",
    "diatom": "硅藻",
}

REJECT_REASONS = {
    "size_mismatch": "图像实际尺寸与视野记录声明尺寸不一致",
    "bitdepth_mismatch": "图像位深与记录要求位深不一致",
    "unreadable": "图像文件无法读取或格式不受支持",
    "illumination_uneven": "背景光照不均超出校正阈值，拒收",
}

REVIEW_REASONS_ZH = {
    "low_confidence": "检测置信度低于阈值",
    "class_ambiguous": "形态相近类别得分接近，归类存疑",
    "abnormal_split_area": "分水岭拆分候选框面积明显异常",
    "edge_truncated": "个体紧贴图像边缘，可能被裁切",
}
