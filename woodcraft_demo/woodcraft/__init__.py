"""木作工序轨迹约束演示系统。

模块划分：
- parser     工序文本解析（E_STEP_PARSE）
- generator  固定种子确定性样本生成（文本 + 轮廓 PNG + 真值）
- calibration 轮廓分割 / 端点标定 / 工作台平面约束
- trajectories 关键帧轨迹构建
- latent     轨迹条件潜变量编码与确定性推进
- renderer   Pillow 逐帧解码与工具绘制
- evaluate   端点定位与轨迹贴合度（E_TRACK_DRIFT）
- coverage   步骤覆盖核对（遗漏 / 乱序）
- metadata   逐帧索引导出与 E_META_GAP 校验
- storage    SQLite 持久化与按步回看
- pipeline   全流程编排
- verify     验收自检（对照生成器真值）
"""

__version__ = "1.0.0"
