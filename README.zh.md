# 纸质老化判定：桶式微批次训练复核框架

面向古籍数字化工作室的夜间训练复核。全部语料由本地固定整数种子
生成器产出，不依赖任何外部数据集或服务。框架同时运行两条训练口径：

- **微批次口径**（`aging_trainer/trainer.py`）：按桶宽补齐、行掩码、
  乱序到达、重复投递去重、微批次 + 梯度累积。
- **顺序参考口径**（`aging_trainer/reference.py`）：按页标识逐条顺序、
  无补齐、逐窗口累积的独立基准。

两者共用同一固定种子参数初始化与同一掩码交叉熵口径，审计模块
（`aging_trainer/audit.py`）逐条核对并给出“可交付 / 不可交付”裁决。

## 环境准备（WSL Ubuntu）

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
```

本机已验证：Python 3.14、PyTorch 2.15（CPU）、NumPy 2.5。

## 常用命令

```bash
# 单组预设（含账目落盘）
python3 -m aging_trainer.cli run P04_seed41_wide_dupheavy --out artifacts/runs

# 9 组变化配置各跑 3 轮，校验逐字段完全一致（要求 5）
python3 -m aging_trainer.cli matrix --rounds 3 --scope matrix

# 含 5 组边界配置的全量复算（要求 8）
python3 -m aging_trainer.cli matrix --rounds 1 --scope all

# 20 万页最大档资源压测（要求 4）
python3 -m aging_trainer.cli scale --out artifacts/runs

# 按页回读：进入哪个窗口、何计权、对应更新步参数偏差（要求 7）
python3 -m aging_trainer.cli readback artifacts/runs/P04_seed41_wide_dupheavy 17

# 测试套件（含故障注入）
python3 -m pytest -q
```

## 目录与产物

每次运行先清空目标目录再写入，重跑不残留上一轮记录：

- `ledger_pages.csv`：每条唯一页与每条重复投递一行，含窗口、计权、
  有效行占比、页损失、参考页损失、所在更新步参数偏差。
- `trajectory.npz`：微批次与参考的逐更新步参数快照、窗口归属、页损失。
- `summary.json`：裁决、四项审计检查与资源检查的逐条结论。
- `manifest.json`：配置、桶宽上界、边界标记与语料指纹。

## 业务要求与实现对应

1. **计权一致**：重复投递仅首次计权 1，补传副本计权 0；窗口按
   `页标识 // accum_pages` 划分，可由 `Corpus.canonical_window_of`
   逐条复算；重复计权与漏计清单必须为空，否则整轮不可交付。
2. **掩码损失**：补齐行由布尔掩码清零，不参与求和与归一；逐页损失与
   参考最大相对偏差界限 1e-4；高补齐页（有效占比 <25%）占 50% 时
   界限不放宽，且剔除页数超 1% 即判不通过（默认零剔除）。
3. **参数轨迹**：逐更新步参数绝对偏差界限 1e-6，首个越界步须为空；
   批级平均损失相对偏差界限 0.002；更新步数与 `expected_steps`
   相差不超过 1。微批次在窗口收齐后才在当前窗口参数上求导，
   与乱序到达顺序无关，因此与参考在机器精度内一致。
4. **资源界限**：20 万页下训练耗时比（微批次 / 顺序参考，同一语料、
   只计训练循环）界限 1.8；峰值 RSS 界限 3 GB，相对最小档增幅界限
   400 MB。实测耗时比约 0.17、峰值约 391 MB、增幅约 144 MB。
5. **三轮确定性**：9 组改变种子/桶宽/乱序方案/重复比例的配置各跑
   三轮，`summary.json` 的稳定指纹逐字段相同。
6. **可独立复算语料**：`SplitMix64` 纯整数 RNG 与库版本无关，
   同种子重建语料指纹一致；页数、页长分布、短页与高补齐占比可配置。
7. **按页留存与回读**：见 `ledger.py` 的 `save_run` / `readback_page`。
8. **边界配置**：空批次、单页、页数少于微批次、全等高、全高补齐短页
   均正常完成，无 NaN、无负损失，并在 `edge_flags` 中标识边界类型。

## 容差集中位置

全部界限集中在 `aging_trainer/config.py` 的 `TOLERANCES`，
审计判定集中在 `aging_trainer/audit.py`，便于馆方复核口径。
