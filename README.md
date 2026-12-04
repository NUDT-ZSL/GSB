民俗档案研究员手上有一批在祠堂录制的仪式多轨干声，混录成单声道存档后，锣鼓与诵唱的空间方位和前后层次全部丢失，听感与现场相去甚远。研究员只知道祠堂大致尺寸，没有实测脉冲响应，也没有专业声学测量设备，希望依据房间几何、墙面与地面的吸声系数、各乐器与诵唱者的位置，把干声渲染成听音点处的双耳音频，并要能说明这次还原里早期反射与混响尾音各占多少能量、方位是否与声源排布一致。

任务环境与准备：
在 WSL Ubuntu 上准备 Python 3 运行环境，安装 NumPy 与 soundfile 用于数组运算与 WAV 读写。
题目自带固定种子的房间几何与材质描述文件、仪式多轨干声与事件时刻表，均由本地生成器产出，无需外部音频素材或联网。
运行入口为仓库内命令行脚本，渲染产物、诊断报告与快照文件写入仓库内输出目录。

业务要求：
1. 读取房间几何描述文件，其中给出矩形厅堂的整数厘米长宽高、各面材质编号及材质吸声系数表，以及若干声源坐标与听音点坐标；对坐标越界、材质编号未登记、采样率与干声不一致等情况返回带业务码的结构化错误，不进入渲染。
2. 按镜像声源法逐阶枚举墙面、地面与天花板的镜像声源，用整数厘米坐标精确计算各阶反射相对直达声的到达时刻与入射方向，并按对应墙面吸声系数累乘求反射幅度，阶数上限由可闻时长窗口决定而非固定写死。
3. 依据各面吸声系数用 Sabine 关系求取各频段混响时间，按混响时间生成指数衰减的随机尾音，并用固定种子保证同一房间参数下尾音逐样本可复现；尾音起始点与早期反射窗的截断时刻必须无缝衔接。
4. 按早期反射窗与尾音分别对每个声源干声做重叠保留法快速卷积，早期反射与尾音各自保留独立通道，再按声源级干湿比与预延迟混合；混合前必须做能量归一，避免多阶反射叠加后削波。
5. 按到达方向计算各声源在双耳上的电平差与时间差，将多轨干声按仪式事件时刻映射到左右声道，输出双耳渲染音频，并给出每个声源的方位偏角以便与声源排布表比对。
6. 计算并输出早期反射能量与尾音能量在总能量中的占比、双耳声道间相关度，并按分段时窗给出能量分布，供研究员判断材质假设是否合理。
7. 当研究员修改某一面材质的吸声系数时，仅重算受该材质影响声源的双耳输出与占比指标，其余声源的结果逐样本保持不变；受影响与未受影响声源都要在清单中列明并说明判定依据。
8. 渲染与诊断产物需写入带版本号的快照文件，含房间参数指纹、材质版本与各声源能量占比；重新载入快照时须校验参数指纹，版本不符则拒绝复用并提示重新渲染。

验收：
在解析矩形房间上核对镜像声源到达时刻与方向，并验证双耳电平差与能量占比合理、材质修改后增量与全量重算逐样本一致。

---

## 实现交付与快速运行

本题已在仓库内完整实现上述要求：Python 包 `ritual_binaural/`（几何镜像枚举、
Sabine 混响与固定种子尾音、重叠保留卷积、双耳 ILD/ITD、能量/相关度/分段诊断、
版本快照与指纹校验、材质增量重算）、仓库内命令行入口 `render_ritual.py`、
固定种子数据生成器 `ritual_binaural/generator.py`（产物在 `data/`）、
pytest 套件 `tests/` 与端到端验收 `ritual_binaural/acceptance.py`
（`scripts/run_acceptance.py`）。详细说明见 `docs/USAGE.md`。

```bash
python3 scripts/check_env.py          # 确认 numpy/soundfile/pytest
python3 render_ritual.py generate     # 重新生成固定种子题面数据（data/）
python3 render_ritual.py validate    # 结构化校验，错误带业务码、不进入渲染
python3 render_ritual.py render      # 生成 output/ 双耳音频、诊断报告与快照
python3 -m pytest tests/ -q          # 21 项单元/集成测试
python3 render_ritual.py acceptance  # 37 项端到端验收 -> output/acceptance_report.json

# 单面材质修改的增量重算（受影响声源重算，其余逐样本复用）
python3 render_ritual.py update-material \
  --override data/override_xplus.json --prev-out output \
  --out output/run_xplus_edit
python3 render_ritual.py verify-snapshot \
  --snapshot output/snapshots/snapshot_v1.json --room data/room.json
```

当前工作区已附带一次完整 `render` 产物（`output/binaural_render.wav`、
`output/diagnostics.json`、`output/diagnostics.md`、`output/snapshots/`、
`output/sources/`）、一次材质增量演示（`output/run_xplus_edit/`）以及
全部通过的验收报告 `output/acceptance_report.json`（37/37）与日志
`output/acceptance_run.log`；`tests/` 21 项全部通过。
