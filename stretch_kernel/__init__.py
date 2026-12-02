"""窑炉讲解语音保持音高时长伸缩内核。

模块划分:
- config:   伸缩上界、容差等配置与业务错误码
- generator:固定种子确定性讲解语音 / 逐词真值 / 基频轨迹生成
- alignment:单声道语音与逐词标注装载校验 (E_ALIGN)
- pitch:    基音周期 / 基频逐帧估计
- psola:    基音同步重叠相加时长伸缩 (保持音高、相位连续)
- pipeline: 段级编排, 含重映射、能量起点对齐、超限词与报告
- store:    SQLite 持久化与按段号历史版本
- server:   标准库 http.server 本地查询接口
"""

__all__ = [
    "config",
    "generator",
    "alignment",
    "pitch",
    "psola",
    "pipeline",
    "store",
    "server",
]
