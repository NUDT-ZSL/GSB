# 战斗背景音乐多轨循环重映射程序

把固定种子生成的现场多轨演奏（鼓 / 贝斯 / 键盘三条 44.1 kHz 整数 PCM 音轨，
录制中途两次变速、末尾有未收干净的手动加花）按演奏员标注的段落拍号与目标小节
时长，逐段估计实际拍长并重映射到统一循环时基；用 STFT 相位声码器做保持音高的
时长伸缩，在循环接合点做鼓-贝斯相位对齐与升余弦互补淡化，求解逐段接合增益并
峰值限制，检测并归因残余节奏/电平问题，最后输出完整处理记录与可复现验收报告。

原始任务书见 [`TASK.md`](TASK.md)。

## 快速开始（WSL Ubuntu）

```bash
# 1) 准备 Python 3 环境并安装 NumPy / SciPy（当前解释器已具备时会直接核对通过）
bash setup_env.sh
#   若想使用独立虚拟环境：CREATE_VENV=1 bash setup_env.sh
#   标准 WSL 缺 ensurepip 时先：sudo apt update && sudo apt install -y python3-venv python3-pip

# 2) 一条命令完成：生成固定种子样本 -> 全流程处理 -> 全部验收检查
python3 main.py all
# 也可以直接运行（无子命令时默认 all）：
python3 main.py
```

仅使用已安装依赖的解释器即可（本仓库在 Python 3.14 + NumPy 2.5 + SciPy 1.18 下验证）。

## 分步命令

```bash
python3 main.py generate     # 用固定种子(seed=20261205)重新生成 samples/*.pcm 与注入真值
python3 main.py run          # 处理并写入一轮 records/processing_record.*（内容缓存可复用）
python3 main.py run --full  # 忽略缓存，全部处理单元重算
python3 main.py verify       # 运行 10 项验收（含局部/全量逐采样对照、三类归因自检）
python3 main.py compare A B # 逐采样对比两个输出目录的 loop_*.f32.pcm
```

修改演奏员标记后做增量演示（示例配置见 `records/edits/config_fade_demo.json`，
把 J1 淡化比例 0.50 改为 0.25）：

```bash
python3 main.py run --config records/edits/config_fade_demo.json \
  --output-dir work/demo_fade_inc --cache-dir work/cache \
  --note "J1 淡化比例改为 0.25（增量）"
python3 main.py run --config records/edits/config_fade_demo.json \
  --output-dir work/demo_fade_full --cache-dir work/demo_fade_cache --full
python3 main.py compare work/demo_fade_inc work/demo_fade_full
# 已存档的两进程对照日志：records/cli_incremental_demo.log（四条轨均逐采样一致）
```

## 目录结构

```
config.json                     # 演奏员标注：段落边界/小节数/拍号标记、目标小节时长、
                                # 淡化比例、全部容差与算法参数（修改它即可发起新一轮）
main.py                         # 程序入口（generate/run/verify/compare/all）
requirements.txt / setup_env.sh # 依赖与 WSL 环境准备
loopkit/
  config_util.py                # 配置加载、路径解析、内容哈希
  pcmio.py                      # int16 裸 PCM / float32 原始流 / WAV 读写、文件哈希
  generate.py                   # 固定种子样本生成器（三轨合成 + 注入拍速/相位偏移 + 加花 + 正弦段）
  phase_vocoder.py              # STFT + 相位累加器相位声码器、高精度基频估计
  analysis.py                   # 拍长估计、起振瞬态包络、首拍峰相位、瞬态互相关、后验残差
  windows.py                    # 升余弦互补淡化窗
  gains.py                      # 逐段短时电平增益最小匹配 + 峰值限制
  assembly.py                   # 整数起始偏移、环形布局交叉淡化装配
  residual.py                   # 滑动窗相邻差分/短时电平差/削波签名、三类归因、残差扫描
  cache.py                      # 内容寻址单元缓存（命中/重算统计，支撑增量）
  pipeline.py                   # 端到端编排与全部表格/快照落盘
  records.py                    # 处理记录 JSON + 可读 Markdown（含与上一轮对照）
  verify.py                     # 验收检查、归因降级自检、局部 vs 全量逐采样对照
samples/                        # 固定种子整数 PCM 样本（程序入口同目录体系，可直接运行）
  drums.pcm bass.pcm keys.pcm   # 44.1kHz 单声道 int16 裸 PCM，各 42.0s
  sine_check.pcm                # 392Hz 纯正弦校验段（3.0s）
  injected_markers.json         # 生成器注入真值：逐段拍长/BPM、鼓-贝斯相位偏移等
  MANIFEST.json
output/                         # 每轮处理产物（基线配置的当前结果）
  stretched/S{1,2,3}_{drums,bass,keys}.pcm   # 伸缩后逐段逐轨 int16 PCM
  stretched/sine_check_stretched.pcm/.wav
  loops/loop_{drums,bass,keys,mix}.f32.pcm    # 最终循环 float32 逐采样数据（对照用）
  loops/loop_{drums,bass,keys,mix}.wav        # 16-bit PCM 试听
  fades/J{1,2,3}_weights.npz / _weights.csv  # 两段权重序列与逐采样和
  tables/section_remap.json/.csv              # 拍长估计/伸缩比/重映射位置
  tables/phase_correction.json/.csv           # 接合相位差修正量表
  tables/gains.json/.csv                      # 逐段增益/限幅次数/响度偏差
  tables/joint_metrics.json                   # 逐接合残差指标
  tables/residual_list.json                   # 残差清单（含归因）
  tables/pipeline_snapshot.json               # 本轮完整快照
  acceptance_report.json                      # verify 的 10 项验收结果
  attribution_selftest.json                   # 三类归因降级自检结果
records/
  processing_record.json / .md  # 每轮快照 + 轮次间对照（定位段落号与接合采样位置）
  snapshots/round_XXX.json      # 每轮独立快照
  incremental_check.json        # 改淡化比例/拍速标记后局部 vs 全量对照结论
  cli_incremental_demo.log      # CLI 两进程增量/全量对照存档
  edits/config_fade_demo.json   # 演示用修改配置
work/cache/                     # 内容寻址缓存（可删除，删除后等同全量重算）
```

## 数据与注入真值

`generate.py` 用固定种子 `20261205` 的 `numpy.random.Generator` 合成，重复生成逐字节一致：

| 段落 | 小节×拍 | 原始边界(采样) | 实际拍长 | BPM | 伸缩比 α=目标拍/实际拍 | 重映射长度 |
|---|---|---|---|---|---|---|
| S1 | 8×4 | 0–846720 | 0.6000 s（26460 采样） | 100.00 | 5/6 ≈ 0.833333 | 705600 |
| S2 | 6×4 | 846720–1375920 | 0.5000 s（22050 采样） | 120.00 | 1.000000 | 529200 |
| S3 | 4×4 | 1375920–1764000 | 0.5500 s（24255 采样） | 109.09 | 10/11 ≈ 0.909091 | 352800 |

统一目标：每小节 2.0 s（4/4），目标拍长 `B_t = 22050` 采样（120 BPM）。
每段注入已知鼓-贝斯进入相位偏移（原始采样 S1 +192、S2 +96、S3 +176，正值=贝斯滞后），
经各自伸缩比映射到重映射域的期望相位差为 160 / 96 / 160 采样。
末尾 2.0 s 为 14 个不规则手动加花击点 + 被截断的镲片余音，不属于任何标注段落，切分时排除。

## 处理方法与需求对应

1. **切分与拍长估计**：按 `config.json` 的段落起止采样与 `bars×beats_per_bar` 切三条轨；
   `estimated_beat = (end-start)/(bars×bpb)/sr`。边界由生成器按整数拍网格构造，
   估计与 `injected_markers.json` 真值相对误差为 0（容差 2e-3）。
2. **保持音高伸缩**：`phase_vocoder.py` 用周期 Hann 窗 STFT（n_fft=1024, hop=256），
   相邻帧相位差卷绕估计瞬时频率，输出帧按 `p_o=o/α` 重映射、幅度插值，
   相位累加器按瞬时频率×跳步逐帧累加，OLA 并以窗平方和归一；两端补窗长零填充避免
   边缘归一化放大。纯正弦段 α=0.9 伸缩后实测基频 392.0000 Hz，相对偏差约 7e-8
   （容差 2e-3）。
3. **接合相位对齐**：在重映射片段头部（3 个目标拍）对鼓/贝斯攻击瞬态包络做
   抛物线峰定位，得相位差 Δ（正=贝斯滞后）；贝斯片段起始偏移取 `-round(Δ)`，
   鼓作为参考时钟保持网格锚点。修正后偏移片段重测残差 < 1 采样；与注入缩放真值
   的误差 ≤ 17 采样（容差 24），循环接合分拍偏差 ≤ 32 采样。
4. **互补淡化**：窗长 `F = round(fade_ratio × B_t)`（默认 0.5 → 11025 采样 = 0.25 s）；
   `w_out=cos²(πk/2(F-1))`、`w_in=sin²(...)`，逐采样和恒为 1（实测最大误差 2.2e-16，
   容差 1e-9）。环形布局把三个淡化块与段落主体拼成无缝循环，
   `N = ΣL_i − ΣF_j = 1554525` 采样（35.25 s）；淡化区起止与权重序列落盘。
5. **增益与峰值限制**：以滑动短时窗 RMS 均值为段落电平观测，
   `g_level = 10^(-23/20) / mean(rms_w)`，再施加峰值约束
   `g = min(g_level, 0.97/peak)`（透明峰值限制，不削波）。基线结果
   S1 g=1.4067（限幅窗 1）、S2 g=0.7595（未限幅）、S3 g=0.9834（限幅窗 1）；
   响度偏差 −0.42 / 0.00 / −0.78 dB（容差 ±1.6）；循环混合峰值 0.9709 < 0.999，
   WAV 无满幅越界；另有总线安全增益兜底（基线为 1.0）。
6. **残差检测与归因**：滑动窗计算淡化块内相邻采样差分 RMS、淡化前后拍长窗电平差、
   近满幅平顶计数与修正后相位残差；超阈值接合写入 `output/tables/residual_list.json`
   （含接合号、片段号、采样位置、指标与归因）。归因优先级：削波签名 →
   `peak_limiter_truncation`；相位残差超限 → `phase_misalignment`；
   相邻差分/电平跳变超限 → `fade_window_insufficient`。`verify` 用真实伸缩产物构造
   三种降级环（禁用相位修正 / 淡化比例 0.02 / 硬削波 ±0.99），三类归因全部正确命中
   （见 `output/attribution_selftest.json`）。基线干净循环残差清单为空。
7. **增量重算与逐采样对照**：每个处理单元有内容哈希键（含配置参数、源文件哈希、
   上游产物键与算法版本），缓存命中即复用。修改 J1 淡化比例后增量轮
   15 命中 / 仅 `phase:J1` 重算；修改 S2 拍速标记后 11 命中 / 5 单元重算
   （S2 三条伸缩 + S2 增益 + J1 相位）。`verify` 在隔离临时目录中分别跑
   “缓存增量”与“空缓存全量”，四条循环（drums/bass/keys/mix）逐采样
   `np.array_equal` 全部为真，`first_divergence=null`；CLI 两进程对照同样一致
   （`records/cli_incremental_demo.log`、`records/incremental_check.json`）。
8. **处理记录**：每轮把逐段拍长/伸缩比/重映射位置、正弦基频偏差、接合相位修正表、
   淡化区间与权重误差、逐段增益/限幅次数/响度偏差、残差清单与缓存统计写入
   `records/processing_record.json` 与可读的 `records/processing_record.md`，
   并保存 `snapshots/round_XXX.json`；Markdown 自动生成“与上一轮快照对照”，
   按段落号 / 接合 id / 采样位置列出参数与残差变化。

## 验收结论（当前仓库状态）

`python3 main.py verify` 输出 `合计 10/10 项通过；总体: PASS`：

- 拍长估计 vs 注入标记：三段相对误差 0；切分边界一致。
- 正弦伸缩基频相对偏差 `6.7e-8`（容差 `2e-3`）。
- 接合相位：真值误差最大 16.5 采样（容差 24），修正后残差 ≤ 0.5 采样（容差 32）。
- 淡化权重和最大误差 `2.2e-16`（容差 `1e-9`），区间长度正确。
- 响度偏差最大 0.78 dB（容差 1.6），混合峰值 0.9709，无削波。
- 三类归因降级自检全部通过；增量（改淡化比例 / 改拍速标记）局部与全量逐采样一致。

## 备注

- 所有随机量仅用于样本生成且由固定种子决定；处理管线本身确定性、无随机数，
  重复运行结果一致。
- `work/` 为内容缓存与临时对照目录（已 gitignore），删除后 `run` 等同全量重算；
  `output/` 与 `records/` 为应保留的交付产物。
- 试听产物为 16-bit WAV；逐采样对照使用 `*.f32.pcm`（float32 原始流）。
