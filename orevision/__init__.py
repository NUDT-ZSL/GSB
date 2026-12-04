"""矿石分选输送带灰度帧校正与边缘残差量化项目。

模块划分：
- config: 配置加载与路径解析
- synth: 固定种子样本生成器（帧序列 / 暗角真值 / 标定点 / 轮廓真值）
- io_data: 数据集读取与 E_INPUT 校验
- correction: 平场径向暗角估计 + 多项式照度补偿
- edges: 边缘检测、法向定位残差、形态直径
- regions: 四角/中心分区统计
- report: 逐帧统计、尺寸分档、不合格清单
- events: 暗角参数变更事件与局部/全量重算比对
- pipeline: 端到端批处理编排
- gui: Tkinter 交互界面
- cli: 命令行入口
- acceptance: 验收指标核对
"""

__version__ = "1.0.0"
