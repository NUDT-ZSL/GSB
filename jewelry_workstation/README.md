# 珠宝多焦面微距处理台

对固定种子生成的多焦面整数像素微距图像，逐焦面估计偏心径向暗角增益场并平场，
再以焦点度量逐像素择取清晰焦面融合，输出亮度不均匀度、切面边缘清晰度报告与
可疑像素复核清单。仅依赖 NumPy 与 Pillow，形态学、高斯模糊、径向拟合均为本地实现。

## 环境准备（WSL Ubuntu）

```bash
python3 -m pip install -r requirements.txt
```

Tkinter 随 Python3 标准库提供，但需要系统的 Tcl/Tk 共享库。本机无 sudo 权限时，
已用 `apt-get download` + `dpkg-deb -x` 把 `tk8.6/tcl8.6/libtk8.6/libtcl8.6`
解压到本地前缀，启动界面先执行：

```bash
source env.sh
```

有 `sudo` 的机器可直接：`sudo apt-get install -y python3-tk tk8.6 tcl8.6`。
无显示环境（无 `DISPLAY`）时跳过界面，样本生成与处理流程均可纯命令行运行。

## 三个入口

1. 固定种子样本生成：
   ```bash
   python3 generate_samples.py --out output/sample_a --replay-check
   ```
   产出整数像素焦面序列、标称焦距、暗角增益场真值、清晰结构参考图、
   构造离焦标注与注入暗角残余。`--replay-check` 连跑两次逐像素比对，验证确定性。

2. 平场与融合处理流程：
   ```bash
   python3 run_pipeline.py --sample output/sample_a --out output/result_a
   ```

3. 本地图像与报告展示界面：
   ```bash
   source env.sh
   python3 viewer.py --sample output/sample_a --result output/result_a
   ```
   可逐焦面切换原始图、平场图、三种窗口半径焦点度量图、离焦叠加、估计/真值增益场，
   并对照质量报告与可疑像素清单；底部按钮查看融合图、焦面索引图、置信度图等。

## 处理流程要点

- 平场：大尺度灰度闭运算提取低频照明背景，强平滑后做偏心径向 `1 + a·r² + b·r⁴`
  低阶多项式拟合；光轴中心由多焦面平均照明场峰值 + 抛物线亚像素精修联合估计；
  增益上限不超过构造暗角真值峰值的 1.2 倍，再做平场除法。
- 不均匀度：在固定评价区域、大尺度平滑照明场上统计标准差与极差，逐焦面给出降幅，
  降幅不足 15% 标记“校正不足”。
- 焦点度量：拉普拉斯能量 × 梯度方向一致性，窗口半径 1/3/5 对比，主半径取 5；
  输出逐像素清晰焦面索引图、置信度图；度量低于像素峰值 40% 标逐焦面离焦，
  像素级离焦用 Otsu 自适应分割并与构造离焦位置核对。
- 融合：softmax 软权重在焦面切换边界邻域加权混合，抑制亮度断层，同时保留硬择取对照图。
- 可疑像素：灰度越界、暗角残余（自动排除镶口暗缝等真实暗结构）、角落不达标区域，
  输出 `suspicious_pixels.csv` 并与人为注入残余比对覆盖率。

## 重拍前后对比

校正参数（共享光轴中心、径向系数、增益限幅）与全部结果都保存在结果目录。
对同一镶嵌件重拍后，用相同 `--sample` 结构替换 `raw/` 图像并重新运行 `run_pipeline.py`，
对比新旧 `quality_report.json` 的降幅、清晰度保持率与可疑清单即可。

## 测试

```bash
python3 -m pytest tests/ -q
```

覆盖确定性重放、整数像素范围、平场降幅 ≥15%、增益场偏差、1.2 倍限幅、
离焦标注 IoU、融合锐度保持率与注入残余覆盖率。
