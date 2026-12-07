# 隧道声学自检终端分频带质量评估系统

本机离线运行，仅依赖 NumPy 与标准库（sqlite3、argparse、json）。

## 快速开始

```bash
# 1. 按固定种子生成自检样本（发送扫频 + 逐终端回采 + 清单 + 内嵌真值）
python3 -m tunnel_check generate --out samples/

# 2. 评估一个班次，结果写入 SQLite，并输出质量报告与待复核清单
python3 -m tunnel_check evaluate --samples samples/ --db results.db \
    --shift-id 20261208-A --shift-time 2026-12-08T06:00:00

# 3. 重出某次报告 / 查看单终端历次趋势
python3 -m tunnel_check report --db results.db            # 默认最新 run
python3 -m tunnel_check history --db results.db --terminal T02

# 4. 验收（24 项检查：真值核对、三类纯故障分支、复现性、不可评估标记等）
python3 tests/acceptance.py
```

## 样本目录结构（生成器输出）

- `send.npy`：全线统一的固定扫频自检音（float64 波形）。
- `capture_<终端号>.npz`：逐终端回采（`data` + `sample_rate`）。
- `terminals.json`：终端清单（位置、线路长度、标称时延、采样率、帧长帧移、回采文件名）。
- `config.json`：固定保存的评估配置（扫频范围、分帧、逆滤波正则、归因阈值），评估时回读重算。
- `truth.json`：生成器内嵌故障真值，仅供验收核对，评估流程不读取。

## 评估流程（对应业务要求）

1. **一致性校验**：采样率、帧长帧移与清单不符、回采缺失、长度过短的终端标记
   `SAMPLE_RATE_MISMATCH` / `FRAME_CONFIG_MISMATCH` / `MISSING_CAPTURE` /
   `CAPTURE_TOO_SHORT`，其余终端照常评估。
2. **互相关对齐**：以发送扫频为参考定位时延峰值，频域比值法（Welch 平均）
   估计传递函数；时延偏差超半帧或置信度不足的终端降级标记。
3. **最小相位逆滤波补偿**：由 |H| 经实倒谱构造最小相位逆滤波器，Wiener 正则
   `eps = (|H|中位数 / (2·Gmax))^2` 将任意频点逆增益限制在 `max_inverse_gain_db`
   （默认 12dB）以内——深凹陷接近噪声底的频带不被无界放大，补偿后仍残留
   明显凹陷的频带标记为候选线路异常。
4. **分频带指标**：补偿后分帧分频带计算 SNR（最小二乘残差法）、THD（帧内基频
   及其 2/3/4 次谐波）、削波占比（按峰值触顶样本计数，在补偿前原始回采上统计，
   避免逆滤波抹平削波平台）。
5. **归因**：孤立凹陷 → 设备故障（派单检修）；多终端同频带一致凹陷 → 共模
   （暂缓复核）；宽频瞬时能量抬升 → 气动噪声（暂缓）；残差峰因数高 → 脉冲干扰
   （暂缓）；削波越限 → 传感器松动（派单）。
6. **可复现生成**：种子 + 终端号派生随机流，同配置下波形、时延、真值逐比特一致。
7. **SQLite 存储**：`runs` / `terminal_status` / `transfer` / `metrics` /
   `attribution` 五表按班次追加；逐终端输入摘要（SHA-256）识别变化，
   `changed_since_prev` 标记，`history` 子命令回看趋势。
8. **确定性报告**：报告与待复核清单仅取决于班次输入与配置（不含挂钟时间），
   同配置重跑逐字段一致。

## 目录

- `tunnel_check/config.py`：配置与哈希。
- `tunnel_check/dsp.py`：扫频、对齐、传递函数、最小相位逆滤波、指标。
- `tunnel_check/generator.py`：固定种子样本生成器（含真值）。
- `tunnel_check/pipeline.py`：评估流水线。
- `tunnel_check/attribution.py`：归因规则。
- `tunnel_check/db.py`：SQLite 模式与读写。
- `tunnel_check/report.py`：质量报告与待复核清单。
- `tunnel_check/cli.py`：命令行入口。
- `tests/acceptance.py`：验收脚本。
