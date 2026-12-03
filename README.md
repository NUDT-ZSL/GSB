结构生物学实验室在分析一批蛋白序列时，把每个残基的理化性质与进化信息编码成嵌入向量，沿序列轴送入注意力评分流程。为控制显存，评分前需要对嵌入做分块前向：按残基位置把序列切成若干块，逐块计算激活（ReLU 或 GELU）后，再按注意力头所需的布局把块内结果转置重排成连续张量。近期研究员发现部分蛋白的注意力得分在块边界附近出现跳变，怀疑分块激活与转置重排引入了数值偏差或块间边界错位，但实验室没有独立的参照结果可对照。研究员需要一套本地可反复执行的算子工作台，输入固定种子生成的序列嵌入与分块配置，输出分块边界元数据、逐块激活值、按目标布局转置后的连续张量、访存统计以及与独立整块参考实现的逐元素误差，用于定位偏差来源并决定分块策略。

任务环境与准备：
准备 Python 3.10 及以上运行环境，并在该环境中安装 NumPy 用于张量运算与统计。
在 WSL Ubuntu 的本地工作目录创建项目，运行入口使用 Python 脚本，不依赖网络或外部服务。
样本由固定种子生成器在本地产生，结果报告写入工作目录下的 JSON 文件，便于重复运行核对。

业务要求：
1. 读取固定种子生成的蛋白序列嵌入张量与分块配置，按配置的块大小沿序列轴切分，输出块数量、每块的起始与结束残基位置及是否含尾部不整除余量，保证各块首尾相接、完整覆盖序列且无重叠。
2. 对每个分块按配置的激活类型（ReLU 或 GELU）计算激活值，对 GELU 采用固定公式并保留全部中间值，使单块激活结果与不切分时整块计算的对应切片在数值语义上一致，同时记录块内是否存在接近饱和的极值元素。
3. 按注意力头布局把每块激活结果转置重排为目标维度顺序，输出重排后的连续张量和步长信息，并以目标布局的元素索引升序逐块写入，保证重排张量中每个元素来自唯一确定的源块与源残基。
4. 在分块激活与转置阶段分别统计每块读取、写入的字节数与块内处理耗时，输出按块号组织的访存与耗时账目，使用户能对比不同块大小下各块的访存开销与时间分布。
5. 用独立实现的整块激活与整块转置作为参考，在相同输入上逐元素比较分块结果与参考结果，输出激活和重排张量的最大绝对误差、误差所在块号及对应残基位置，不以整体平均误差掩盖局部块异常。
6. 构造或加载块大小不能整除序列长度、含尾部余量的分块配置，检查尾部块的处理路径与整数余量计算，输出尾部块的实际长度与激活值，并在逐元素比对中将尾部块单独标记。
7. 提供按固定种子生成序列嵌入与分块配置的确定性样本生成器，可配置序列长度、嵌入维度、块大小、激活类型与头部数量，使同一配置每次生成相同嵌入与分块，供上述核对重复执行。
8. 将分块边界、逐块激活、重排张量摘要、访存耗时账目和逐块误差写入结构稳定的 JSON 报告，报告含配置摘要与结果摘要，两次相同输入运行产生的报告内容一致，便于研究员回看和比对。

验收：
以固定种子样本核对分块覆盖完整无重叠，与整块参考实现逐元素比对激活与重排最大误差，并验证尾部余量块与报告可复现。

---

## 工作台使用说明

### 环境

项目仅依赖 Python 3.10+ 与 NumPy：

```bash
python3 -m pip install -r requirements.txt
```

### 快速运行

默认配置会生成 97 个残基、48 维嵌入、每块 16 个残基的 GELU 样本；因为
`97 % 16 == 1`，默认样本天然包含 1 个残基的尾部余量块。

```bash
python3 run_workbench.py
```

常用参数：

```bash
python3 run_workbench.py \
  --seed 20261204 \
  --sequence-length 97 \
  --embedding-dim 48 \
  --chunk-size 16 \
  --activation gelu \
  --heads 4 \
  --layout heads_head_dim_sequence \
  --report report.json \
  --artifact-dir artifacts
```

可选布局：

- `heads_head_dim_sequence`：`[L, D] -> [L, H, Dh] -> [H, Dh, L]`，默认布局。
- `heads_sequence_head_dim`：`[L, D] -> [L, H, Dh] -> [H, L, Dh]`。

`embedding_dim` 必须能被 `heads` 整除。激活可选 `relu` 或 `gelu`；GELU
固定使用 `0.5 * x * (1 + erf(x / sqrt(2)))`，并逐块保留
`scaled_input`、`erf_scaled`、`cdf` 三个中间数组。

### 输出

- `report.json`：结构稳定的完整 JSON 报告。
- `artifacts/sample_embedding.npy`：固定种子生成的输入嵌入。
- `artifacts/chunked_activation.npy`：分块激活后拼回的完整激活张量。
- `artifacts/activation_reference.npy`：独立整块激活参考。
- `artifacts/transposed_chunked.npy`：分块路径生成的目标布局连续张量。
- `artifacts/transposed_reference.npy`：独立整块转置参考。

报告包含：

- `chunking.boundaries`：块号、起止残基、长度、尾部余量标记与覆盖校验。
- `activation_result.per_block`：逐块激活值、GELU 中间值、近饱和极值位置、
  访存与耗时账目。
- `transpose_result`：完整连续张量、形状、元素/字节步长、逐块转置值与
  目标布局扁平索引写入区间。
- `comparisons`：激活与转置的全局及逐块最大绝对误差、块号、残基位置、
  首个超容差元素；尾部块单独标记。
- `tail_validation`：整数余量、尾部实际长度及尾部激活值。
- `memory_timing_accounting`：按块号组织的激活/转置读写字节日账与耗时账目。

### 耗时口径与可复现性

默认 `--timing-mode deterministic` 使用确定性的逻辑工作量模型计算每块
`estimated_ns`。该模型由逻辑读写字节数和元素数推出，保证相同输入产生
字节完全一致的 JSON，适合比较不同块大小下的相对开销分布。

若需要真实墙钟观测，使用：

```bash
python3 run_workbench.py --timing-mode measured
```

此时报告会额外包含 `measured_ns`，但真实计时天然受操作系统调度影响，
不承诺两次运行字节一致。默认的确定性模式则承诺重复运行一致。

### 验收

运行测试：

```bash
python3 -m unittest discover -s tests -v
```

生成两份独立报告并检查内容、覆盖、尾部与误差：

```bash
python3 run_workbench.py --report report-a.json --no-artifacts
python3 run_workbench.py --report report-b.json --no-artifacts
python3 verify_report.py report-a.json --compare report-b.json
```

`verify_report.py` 会独立检查：

- 每块首尾相接、完整覆盖且无重叠；
- 尾部块长度等于 `sequence_length % chunk_size`；
- 激活/转置最大绝对误差与逐块误差均在容差内；
- 尾部块在两类逐元素比较中均被标记；
- 目标张量 C 连续、写入区间唯一覆盖全部元素；
- 两次确定性运行的报告字节一致。
