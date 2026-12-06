# 乳品液相检测曲线离线分离与谱峰读数工具

面向乳品检测实验室复核场景的本机离线工具：读取批次检测曲线数值序列与同步采样通道录音，
完成统一时间基准对齐、对数幅度谱/谐波能量特征提取、基于本底噪声参考谱基的 NMF 干扰分离、
异常声事件聚合、分离后曲线的导数法谱峰读数、分离前后 SNR 与峰漂移判定、SQLite 留痕与
可交互诊断视图，并内置固定种子合成样本生成器与验收自检。

仅依赖 Python 3.10+、NumPy、SciPy 与标准库 `sqlite3`，不访问网络、不依赖浏览器 CDN。

## 快速开始

```bash
# 1) 准备环境（当前机器已具备 numpy/scipy 时可跳过）
bash scripts/setup_env.sh          # 可选：创建 .venv 并安装 requirements.txt

# 2) 一键生成样本 + 跑全部批次 + 验收 + 回看
bash scripts/run_demo.sh

# 或手动执行
export PYTHONPATH=src
python3 -m dairy_lab.cli generate-all --data-root data/batches
python3 -m dairy_lab.cli run-all --data-root data/batches -v
python3 -m dairy_lab.cli verify
python3 -m dairy_lab.cli list

# 不设置 PYTHONPATH 时可用仓库根目录入口（自动加入 src）
python3 run.py verify
python3 run.py query -b DEMO-BATCH-01
```

也可以安装为命令行工具：`pip install -e .` 后使用 `dairy-lab ...`。

## 批次目录约定

合成生成器产出的批次目录（手工数据按同样结构放置即可）：

```
<data-root>/<BATCH_ID>/
  batch.json                              # 批次配置：种子、时长、采样率、通道、注入峰/事件
  curves/<CHANNEL>.csv                    # 检测曲线，表头 time_s,value（单列数值亦可）
  audio/<CHANNEL>.wav                    # 同步采样通道录音，单声道 PCM16
  noise_ref/bg_reference.wav               # 标称设备本底噪声参考片段（NMF 噪声谱基）
  noise_ref/bg_reference_curve.csv        # 曲线域本底参考（用于峰显著性噪声尺度，可选）
  truth/peaks_true.csv                    # 合成样本峰真值（仅生成器产物）
  truth/events_true.csv                   # 气泡声事件区间真值
  truth/generation_meta.json
```

输入校验抛出带可区分错误码的异常（CLI 以退出码 2 输出 `[CODE] ...`）：

| 错误码 | 含义 |
| --- | --- |
| `MISSING_INPUT` | 批次目录/通道文件/本底参考缺失 |
| `SAMPLE_RATE_MISMATCH` | 录音或曲线采样率与配置声明/通道间不一致 |
| `FRAME_LENGTH_MISMATCH` | 通道间样本帧数/STFT 帧参数不一致、音频短于帧长 |
| `CHANNEL_MISMATCH` | 曲线与录音通道集合或配置声明不一致 |
| `TIME_BASE_MISMATCH` | 曲线/录音时长与配置时长偏差超容差 |
| `CONFIG_ERROR` | 配置文件缺失或 JSON 非法（退出码 3） |

## 命令一览

```bash
# 生成单个/全部合成批次（同一配置重复运行逐字节一致）
python -m dairy_lab.cli generate -c configs/samples/demo_batch.json --data-root data/batches
python -m dairy_lab.cli generate-all

# 运行批次（按批次号或目录）；结果在 output/batches/<BATCH_ID>/，数据库 output/lab_analysis.db
python -m dairy_lab.cli run -b DEMO-BATCH-01 -v
python -m dairy_lab.cli run -d /path/to/<BATCH_ID> --config configs/pipeline.json
python -m dairy_lab.cli run-all --data-root data/batches

# 从 results.json 重建诊断 HTML
python -m dairy_lab.cli report -b DEMO-BATCH-01

# 按批次号回看 SQLite 中最近一次（或 --all-runs 全部）读数与重测理由
python -m dairy_lab.cli query -b SINGLE-PEAK-01
python -m dairy_lab.cli query -b DEMO-BATCH-01 --json
python -m dairy_lab.cli list

# 验收自检（临时目录 verify_work/）
python -m dairy_lab.cli verify
```

## 处理流水线与方法

1. **读取与对齐**（`io_batch.py`、`features.py`）：校验采样率/帧长/通道/时间基准；
   音频按 Hann 窗 STFT（默认 `n_fft=512, hop=256`，8 kHz），帧中心时间构成统一帧格；
   曲线时间轴插值到帧格用于跨域映射。逐通道输出长表 `features.csv`
   （`batch_id,channel,frame,freq_bin,freq_hz,log_magnitude,harmonic_energy`），
   其中对数幅度谱为 `log(1+|X|)`，谐波能量图以每个频率槽为基频累加前 8 次谐波能量。
2. **NMF 分离**（`nmf.py`）：先对本底参考谱做乘性更新 NMF 得噪声谱基 `W_noise`（默认 5 基，
   列 L1 归一化）；再对每通道观测幅度谱 `V` 固定噪声字典拟合噪声激活 `H_noise`
   （固定字典乘性更新），得干扰重建 `V_interf=W_noise H_noise`；对残差
   `R=max(V-V_interf,0)` 再做秩 8 的自由 NMF 得信号/异常重建 `V_signal=W_s H_s`。
   由此生成帧格对齐掩码 `M_interf=V_interf/(V_interf+V_signal)`、
   `M_signal=V_signal/(V_interf+V_signal)` 与每通道干扰能量占比
   `rho=ΣV_interf²/ΣV²`（纯本底样本约 0.8，含气泡/泵脉冲的综合批次约 0.38–0.41）。
   输出 `separation_mask.npz`（矩阵）、`separation_mask.csv`（长表）与
   `interference_ratio.csv`；并用掩码复谱重建 `separated_audio/<CH>_signal.wav`
   与 `_interference.wav`。两阶段锚定避免自由信号字典把本底噪声误吸收到信号侧。
3. **异常声事件**（`events.py`）：在信号掩码分离幅度上计算逐帧短时能量
   `log(1+Σ|X_s|²)` 与谱平坦度；门限取中位数 + MAD 稳健倍数（平坦度另有绝对下限）。
   能量/平坦度任一越限为候选帧，按 `max_gap_s` 桥接、按 `min_duration_s` 过滤短簇，
   输出起止帧/秒、通道与触发类型 `energy|flatness|both`。默认最短 0.45 s，
   可滤除泵脉冲等短点击簇，保留秒级气泡破裂区间。
4. **曲线峰读**（`curve_sep.py`、`peaks.py`）：曲线侧先用中值基线 + 稳健 MAD
   识别泵脉冲/气泡尖峰离群样本并替换，再在事件区间做边缘余弦渐变的强平滑；
   峰读时统一 Savitzky-Golay 滑动平滑（默认窗 0.40 s、3 阶）与一阶中心差分，
   `find_peaks` 按 `prominence`（`max(绝对门限, 4×参考噪声σ)`）与峰高稳健选峰，
   再在导数正→负过零点线性插值亚样本定位。峰宽取相邻峰间区间最小谷底与
   外侧基线 5% 高度交叉（谷-谷宽），并给半高宽；默认 `min_fwhm_s=0.30`
   过滤泵脉冲/气泡尖峰残留的窄刺峰（真实色谱峰 FWHM 显著更宽）；相邻峰输出
   谷深、谷深比与色谱分离度 `Rs=2Δt/(w左+w右)`。清单见 `peaks.csv`（分离后）
   与 `peaks_pre.csv`。
5. **质量与重测**（`quality.py`）：对原始曲线与分离后读数曲线分别估 SNR
   （峰幅 / 相对 2 s 宽窗趋势残差 RMS，dB），输出改善量；用匈牙利全局最优匹配
   分离前后峰，计算峰位/峰高漂移。触发重测的硬规则：
   `NO_READABLE_PEAK`（无显著峰）、`SEPARATION_GAIN_LOW`（ΔSNR<2 dB）、
   `SNR_POST_LOW`（<12 dB）、`PEAK_POSITION_DRIFT`（>0.35 s）、
   `PEAK_HEIGHT_DISTORTION`（>20%）、`EXCESSIVE_RAW_PEAKS`（>6 个分离前峰消失）。
   所有阈值在 `configs/pipeline.json` 的 `quality`/`peaks`/`events` 节可调，
   判定所依据的配置版本与配置文件 SHA256、运行时间戳写入 SQLite `runs` 表。
6. **合成样本**（`synthetic.py`）：固定种子（`default_rng(SeedSequence([seed,通道,用途]))`）
   按批次配置注入高斯谱峰（位置/峰高/σ）、曲线与录音本底噪声（同谱形着色噪声）、
   周期泵脉冲（曲线窄尖峰 + 录音阻尼 110 Hz 脉冲/低频 thump）、气泡事件区间
   （曲线密集毛刺+随机尖峰；录音宽带爆发+随机气泡啁啾）。输出真值峰/事件 CSV；
   所有文件无时间戳，字符串标签用 CRC32 派生随机种子，重复运行目录哈希逐项一致。
7. **诊断视图**（`report.py` + `diagnostic_template.html`）：每批次生成自包含
   `diagnostic.html`：批次结论卡（SNR/漂移/重测理由）、各通道原始/分离曲线与
   分离前后峰标记（可开关）、峰参数与真值核对表、事件列表 + 时频谱/掩码画布；
   点击事件展开详情并缩放高亮对应掩码区域；重测理由表与产物路径。
8. **SQLite**（`storage.py`，`output/lab_analysis.db`）：`runs / mask_summary /
   peaks(pre|post) / events / retest_suggestions` 表，`query -b <批次>` 按批次号
   回看最近运行（`--all-runs` 全部历史），支持换人复核复现同一结论。

## 内置验收样本

`configs/samples/` 提供四个批次：

- `single_peak.json` → `SINGLE-PEAK-01`：单成分峰（t=8.0 s, A=1.0, σ=0.9 s）+ 本底噪声；
  验收要求检出 1 峰、峰位误差 ≤0.25 s、峰高相对误差 ≤12%、判定通过。
- `close_double.json` → `CLOSE-DOUBLE-01`：紧邻双峰（9.0/10.6 s，σ=0.55 s）；
  验收要求检出 2 峰、位置/峰高达标、分离度与理想几何真值偏差 ≤25%、判定通过。
- `noise_only.json` → `NOISE-ONLY-01`：纯本底噪声无峰；验收要求 0 个可信峰且标记需重测
  （`NO_READABLE_PEAK`）。
- `demo_batch.json` → `DEMO-BATCH-01`：3 通道、10 个真值峰、3 个气泡事件、周期泵脉冲。
  最终判定：CH1/CH2 的真实峰分离后漂移在容差内（通过，事件区残留宽毛刺以未匹配峰
  展示）；CH3 的 BUB-3 与 TRUE-32 重叠，峰高漂移 26.9% 超容差，标记
  `PEAK_HEIGHT_DISTORTION` 需重测，诊断视图可展开 BUB-3 高亮掩码区域核对。

`python -m dairy_lab.cli verify` 会在 `verify_work/` 中：两次生成同配置并逐文件比对 SHA256；
构造采样率/帧长/缺失三类错误夹具并核对错误码与 CLI 退出码；运行全部样本并按真值核对
峰位/峰高/分离度与事件区间覆盖率；重跑单峰批次比对 CSV 字节一致；检查 SQLite 回看与
诊断页 JS 语法（存在 `node` 时 `node --check`）。

## 目录结构

```
src/dairy_lab/      # 工具包（cli/pipeline/各算法模块/report 模板）
configs/            # pipeline.json 判定参数 + samples/ 批次配置
scripts/            # setup_env.sh、run_demo.sh
data/batches/       # generate-all 产物（git 忽略）
output/             # 流水线产物、diagnostic.html、lab_analysis.db（git 忽略）
verify_work/        # verify 临时工作目录（git 忽略）
USAGE.md            # 本文档
```
