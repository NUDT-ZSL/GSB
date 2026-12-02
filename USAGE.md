# 冻结帧巡检程序使用说明

## 运行环境

- Python 3（开发验证版本 3.14）
- NumPy（开发验证版本 2.5）

安装依赖：

```bash
python3 -m pip install numpy
```

## 一键巡检

```bash
python3 inspect_freeze.py
```

首次运行即在 `sample_output/` 写出固定种子演示序列（无需外部素材或网络），
并在终端打印时间轴视图与真值对照。重复运行同参数输出字节级一致。

常用参数：

```bash
python3 inspect_freeze.py \
  --output-dir sample_output \
  --scene borehole \
  --seed 20261203 \
  --noise-amplitude 2 \
  --diff-threshold 100 \
  --freeze 24:2:link \
  --freeze 36:9:gap_link \
  --static 50:8
```

- `--freeze 锚帧:长度[:link|gap_link]`：注入链路冻结，可重复传入；
  `gap_link` 跨越时间戳间断并被自动截断为两个真值区间。
- `--static 起始帧:长度`：注入真实静止镜头，可重复传入。
- `--scene`：`borehole`（井筒）或 `heatexchanger`（换热流程）。

## 验收测试

```bash
python3 -m unittest discover -s tests -v
```

测试覆盖：固定长度整数签名、首帧/间断不可比、短冻结不吞并不漏检、
间断截断、成因标注、真值逐区间对照、局部重算与全量重算逐帧一致、
过期快照拒绝沿用、CLI 端到端输出。

## 输出文件（`sample_output/`）

- `demo_frames.npz`：演示帧、帧号与逐帧解码时间戳
- `ground_truth.json` / `ground_truth_intervals.csv`：注入冻结真值与静止帧标注
- `frame_signatures.csv`：逐帧 16x16 整数像素签名（固定 256 长度）
- `frame_diff_energy.csv`：逐帧差分能量，首帧与间断处 `comparable=False`
- `freeze_intervals.csv`：冻结区间起止帧、持续帧数、时间戳与成因
- `evaluation_report.json`：漏检/误报、帧归属与持续帧级差值
- `recompute_comparison.json`：局部重算 vs 全量重算，含首个不一致帧/字段
- `snapshot.json`：带序列版本与帧覆盖范围的快照
- `timeline.txt`：时间轴文本视图
- `run_summary.json`：单次运行汇总

## 判定口径

- 签名：固定网格切块取均值，按量化步长四舍五入为 `int64`，长度恒定。
- 差分能量：相邻帧签名逐元素绝对差之和；首帧与时间戳不连续处标记不可比，
  不参与聚合，杜绝用旧值顶替造成的虚假冻结。
- 区间：连续低于阈值的可比较边聚合成区间，不设最小窗口；两帧冻结也保留。
- 成因：区间内全部边签名完全相等（能量恒为 0）判为链路冻结；
  无完全相等边但能量整体处于量化噪声区间判为真实静止；混合比例判为交替混合段。
