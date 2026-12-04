"""斗拱木构数字化修缮预览与接缝诊断工具包。

模块划分:
    config     - 路径、随机种子与全部诊断阈值
    pngio      - 仅依赖标准库的 8-bit PNG 读写
    model      - Component / Scene / Camera 数据模型与磁盘 IO
    generator  - 确定性构件样本生成器（网格/UV/接缝/法线贴图/相机/参考法线）
    normals    - 面积加权邻域平滑法线
    tangent    - 逐三角形 UV 差分切线基与 Gram-Schmidt 正交化
    seams      - 接缝翻转检测、法线突变统计与分组
    normalmap  - 解析雕花高度场 -> 切线空间法线贴图、采样与变换
    raster     - NumPy 软件光栅化与针孔相机投影
    overlay    - 诊断标注叠加（接缝线、误差顶点）
    verify     - 解析参考法线核对与交叉标注
    snapshot   - 逐构件版本快照、确定性 npz 与版本比对
    report     - 构建报告与汇总 JSON
    pipeline   - 端到端编排
"""

__version__ = "1.0.0"
GENERATOR_VERSION = "dougong-sample-1.0"
