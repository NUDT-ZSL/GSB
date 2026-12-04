"""民俗祠堂仪式多轨干声的镜像声源双耳渲染包。

模块划分：
- errors: 带业务码的结构化错误
- schema: 房间/材质/声源/事件的读取与校验、参数指纹
- geometry: 整数厘米镜像声源枚举、到达时刻与方位
- acoustics: Sabine 混响时间与固定种子尾音合成
- dsp: 重叠保留卷积、双耳 ILD/ITD、能量与相关度指标
- generator: 固定种子的题目数据生成器
- pipeline: 单声源渲染、全量渲染、材质修改增量重算
- snapshot: 版本化快照与指纹校验
- cli: 仓库内命令行入口
"""

__version__ = "1.0.0"
TOOL_NAME = "ritual-binaural"
SNAPSHOT_FORMAT = "ritual-binaural-snapshot/v1"
ROOM_SCHEMA = "ritual-room/v1"
EVENTS_SCHEMA = "ritual-events/v1"

# 标准倍频程中心频率（Hz），材质吸声系数表按此登记。
OCTAVE_BANDS_HZ = (125, 250, 500, 1000, 2000, 4000)

# 空气中声速取 343 m/s（20°C 量级），所有厘米坐标先换算为米再计时。
SPEED_OF_SOUND_M_S = 343.0
