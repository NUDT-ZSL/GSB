"""artguard —— 户外金属雕塑年度巡检本地处理内核。

模块划分：
- codes:      统一业务码与中文说明
- geometry:   作品几何模型、相机约定、射线求交
- render:     确定性软件渲染与部件标签光栅化
- model:      分区几何模型 / 材料容差 / 关键点定义
- generate:   固定种子巡检照片与真值生成器
- features:   Harris 特征、描述子与跨视角匹配
- pose:       PnP 相机运动估计与退化判定
- markers:    表面关键点（测量标靶）检测
- segment:    部件级掩码分离
- keypoints:  多视三角化 / 反投影与偏差计算
- regions:    候选损伤区域聚合与优先级
- store:      本地持久化、版本校验与历史查询
- pipeline:   全量 / 局部重算编排
- api/cli:    HTTP 接口与命令行
- verify:     基于真值的独立验收核算
"""

__version__ = "1.0.0"
SCHEMA_VERSION = 1

DELTA_ABS_TOL_M = 1e-9
OCCLUSION_INCOMPLETE_RATIO = 0.18
