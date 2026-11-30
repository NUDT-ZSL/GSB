# 手语识别归一化/激活融合前向

本项目在 NumPy 上实现手语识别推理链路的融合归一化与激活前向，并提供 FP32
独立参考、低精度数值模拟、分类一致率、逻辑访存量和重复执行耗时报告。

核心路径针对 `[batch, frames, channels]` 中间张量：

1. 以 FP32 Welford 分块统计每行均值和平方和，块间用 Chan 公式合并；
2. LayerNorm 使用减均值的中心化形式，RMSNorm 不做中心化；
3. 在统计阶段之后的同一次尾段遍历中完成仿射缩放、钳位和 GELU/Sigmoid；
4. 归一化后的中间结果不写回全局内存，尾段直接写入 FP16/BF16 输出；
5. 通过固定 8 通道内部微块规范合并顺序，任意调用方 `chunk_size` 得到位级相同输出；
6. 对 FP16/BF16、GELU 指数项、RMSNorm 除数和异常行提供保护与报告。

## 环境与运行

项目使用 Python 虚拟环境和 NumPy：

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
```

本工作区已创建 `.venv` 并安装 `numpy==2.5.5`。若系统缺少 `ensurepip`，可用：

```bash
virtualenv .venv
.venv/bin/python -m pip install -r requirements.txt
```

生成固定种子样本并运行完整演示：

```bash
.venv/bin/python generate_samples.py --output-dir data/generated
.venv/bin/python demo.py --data-dir data/generated --reports-dir reports
```

演示入口会自动加载 `data/generated` 下的本地 `.npz` 中间张量、归一化参数和分类头
权重；文件缺失时会按固定种子自动生成。常用参数：

```bash
.venv/bin/python demo.py \
  --data-dir data/generated \
  --reports-dir reports \
  --warmup-runs 2 \
  --repeat-runs 7
```

安装为可编辑包后也可使用控制台入口：

```bash
.venv/bin/python -m pip install -e .
.venv/bin/signlang-fusion-demo --help
```

运行单元测试：

```bash
.venv/bin/python -m unittest discover -s tests -v
```

## 目录

- `signlang_fusion/config.py`：精度、归一化、激活、钳位和异常策略配置；
- `signlang_fusion/scheduler.py`：按通道分组、共享同一参数副本的调度与形状校验；
- `signlang_fusion/stats.py`：FP32 Welford、Chan 合并、异常行记录；
- `signlang_fusion/fused.py`：融合前向与两趟基线；
- `signlang_fusion/reference.py`：独立 FP32 逐元素参考；
- `signlang_fusion/metrics.py`：最大绝对/相对误差及分位统计；
- `signlang_fusion/classifier.py`：时间均值池化分类头和一致率；
- `signlang_fusion/data.py`：固定种子正态、拉普拉斯、离群点、近零方差样本；
- `signlang_fusion/performance.py`：逻辑访存量与重复耗时；
- `signlang_fusion/reporting.py`：稳定 JSON、配置指纹与不可变报告目录；
- `demo.py`：可执行演示入口。

## 数值与保护策略

### 统计和分块

统计阶段把每行通道切成固定 8 通道微块（末块按实际通道尾长处理）。每个微块在
FP32 中做 Welford 更新，得到 `(n, mean, M2)`，再用 Chan 公式：

```text
n = n_a + n_b
delta = mean_b - mean_a
mean = mean_a + delta * n_b / n
M2 = M2_a + M2_b + delta^2 * n_a * n_b / n
```

LayerNorm 方差为 `M2/n`，RMSNorm 均方值为 `M2/n + mean^2`。最后一个块不足
`chunk_size` 时只统计有效通道，不把尾部补零计入统计。

固定微块和固定 Chan 合并顺序只用于产生规范化统计量，因此调用方
`chunk_size` 不会改变统计量的舍入路径。调用方块大小仍完整驱动尾段按通道分块
调度；报告同时保留调度块数和规范化微块数。测试对
`chunk_size=1,2,3,7,8,16,31` 做位级输出比较。

### 低精度与饱和

- FP16 使用原生 `numpy.float16` 存储；
- NumPy 没有原生 BF16，BF16 用 float32 容器承载已按 round-to-nearest-even
  舍入的 BF16 payload，逻辑字节数仍按 2 字节/元素计算；
- 仿射结果在激活前钳位到配置的 `[clamp_min, clamp_max]`；
- FP16 默认安全范围 `[-60000, 60000]`，BF16 默认 `[-1e30, 1e30]`；
- RMSNorm 分母使用 `sqrt(mean_square + eps)`，且不低于
  `rms_divisor_floor`；
- GELU/Sigmoid 的指数项使用正值下限 `gelu_exp_floor`，避免下溢为无效值；
- GELU 在 `|x| > 10` 时直接使用饱和尾部解析结果，避免 FP32 三次方溢出。

### 异常行

报告按 `[batch, frame]` 记录 `nonfinite_input`、`all_zero_row` 和
`near_zero_variance`：

- `lenient`：非有限值替换为零，近零方差由 `eps`/分母下限保护，并继续计算；
- `strict`：发现非有限值或退化行立即抛出业务错误，拒绝执行。

演示默认使用 `lenient`，因此固定种子样本中的全零与近零方差行仍会完成报告。

## 业务错误码

错误在计算前抛出，返回结构含 `code`、`message`、`details`：

| 错误码 | 含义 |
| --- | --- |
| `SLR-1001` | 输入不是三维张量 |
| `SLR-1002` | 张量形状、通道数、块大小或块数不匹配 |
| `SLR-1003` | 归一化轴非法 |
| `SLR-1004` | `gamma`/`beta` 形状与归一化轴不匹配 |
| `SLR-2001` | 配置非法 |
| `SLR-3001` | `strict` 策略遇到 NaN/Inf |
| `SLR-3002` | `strict` 策略遇到全零或近零方差行 |
| `SLR-4001` | 同配置下已有报告内容冲突 |

`ChunkSchedule` 可声明 `expected_shape`、`expected_channels` 和
`chunk_count`。调度对象只创建一次，所有批/帧行共享同一参数副本。任何不匹配都
会在启动前报 `SLR-1002`，不会截断通道。

## 固定种子样本

默认种子为 `20261130`，四层分别覆盖 LayerNorm/GELU、RMSNorm/Sigmoid、
LayerNorm/Sigmoid、RMSNorm/GELU。每层同时运行 FP16 与 BF16。样本混合：

- 标准正态；
- 拉普拉斯分布片段；
- 30 到 90 的大幅值离群点；
- 每层至少两行 1e-5 标准差的近零方差片段；
- 第一层包含一行全零输入。

每层 `.npz` 还保存由同一随机流生成的小型分类头 `[channels, 8]` 和偏置，分类时
先对帧维做均值池化，再走 FP32 线性层与 softmax。

## 报告

演示写出三个 JSON：

```text
reports/<config_id>/
  error_report.json
  performance.json
  classification.json
```

`config_id` 由实现版本、样本内容摘要、Python/NumPy 版本、精度模式、种子和计时
参数共同哈希得到。因此：

- 同配置再次运行时，三个文件若已存在则直接复用，报告逐字节不变；
- 配置改变时生成新的 `config_id` 目录，旧目录不会被静默覆盖；
- 确定性报告若在同目录出现内容冲突，报 `SLR-4001`。

`error_report.json` 包含输入摘要、按“张量形状 + 精度 + 归一化类型 + 激活”分组
的逐层误差、逐层 Welford 统计、异常行、分类验收和访存摘要。

`classification.json` 包含：

- FP32 参考与融合低精度输出的逐样本 top-1 一致率；
- 两趟低精度基线与融合低精度输出的逐样本 top-1 一致率；
- 分类最大/平均概率偏差；
- 每个精度配置是否可上线。

`performance.json` 包含融合与两趟方案的相同分块调度、逐层和汇总逻辑访存量，以及
预热后的重复执行纳秒耗时；`summary.timing_by_precision` 与
`summary.timing_overall` 汇总中位数耗时和加速比。逻辑访存按 2 字节/元素计数：

```text
两趟：统计读输入 + 归一化读输入 + 写归一化缓冲
      + 激活读归一化缓冲 + 写输出
融合：统计读输入 + 尾段读输入 + 写输出
```

归一化缓冲的写/读各 `N*2` 字节，因此融合方案固定少 `2*N*2` 字节；报告中的
`saved_bytes`、`saved_percent` 和各项 `*_bytes` 可直接交叉核对。分类头参数和
`gamma`/`beta` 不属于中间张量，不计入该逻辑访存统计。

## 验收阈值

内置阈值位于 `signlang_fusion/pipeline.py`：

| 精度 | 最大绝对误差 | p99 绝对误差 | 最小 top-1 一致率 | 最大概率偏差 |
| --- | ---: | ---: | ---: | ---: |
| FP16 | 0.05 | 0.01 | 0.99 | 0.02 |
| BF16 | 0.35 | 0.08 | 0.99 | 0.05 |

固定种子样例会同时检查所有层、两种精度和所有归一化/激活组合。融合方案访存量必须
严格低于两趟方案。
