# 字体预览分层采样统计链路

本项目在 Python 3 标准库内实现一条可复算的统计链路：

- 联合校验 JSONL/JSON 请求日志与分层采样率配置；
- 用固定种子生成逐字节一致的合成日志；
- 用 Horvitz-Thompson 权重还原真实请求量；
- 计算缓存命中率、构建产物复用率的点估计、标准误与正态近似区间；
- 对置信区间做“越界 / 未越界 / 证据不足”三值判定；
- 分解逐层方差贡献，搜索主导不确定性层应补充的采样率与样本量；
- 将输入摘要、归一表、区间、判定与建议原子写入 SQLite；
- 按配置版本并列读取旧结论与新结论，并输出逐层诊断视图。

实现不依赖第三方包，也不启动外部服务。

## 快速运行

```bash
# 根据固定种子与真实命中率生成配置和日志
python3 main.py generate --spec samples/specs/basic-v1.json --out-dir samples/basic-v1
python3 main.py generate --spec samples/specs/basic-v2.json --out-dir samples/basic-v2

# 估计 v1 与 v2；默认写入根目录的 font_preview_snapshots.sqlite3
python3 main.py estimate \
  --logs samples/basic-v1/logs.jsonl \
  --config samples/basic-v1/config.json \
  --db font_preview_snapshots.sqlite3

python3 main.py estimate \
  --logs samples/basic-v2/logs.jsonl \
  --config samples/basic-v2/config.json \
  --db font_preview_snapshots.sqlite3

# 按版本并列展示
python3 main.py compare --db font_preview_snapshots.sqlite3 --old v1 --new v2

# 逐层诊断
python3 main.py diagnose --db font_preview_snapshots.sqlite3 --version v1

# 手工小样本与边界验收
python3 -m unittest discover -s tests -v
```

`generate` 还支持以下显式异常覆盖参数，均可重复使用：

```bash
python3 main.py generate \
  --spec samples/specs/basic-v1.json \
  --out-dir samples/generated-edge \
  --zero-sample-layer debug \
  --all-miss-layer standard \
  --omit-config-layer critical
```

`--omit-config-layer` 只从生成的配置中省略对应层，日志中仍保留该层记录，因此下一次装载会以 `E_LAYER` 拒绝整批。

## 配置格式

推荐使用下面的规范格式：

```json
{
  "config_version": "v1",
  "confidence_level": 0.95,
  "layers": [
    {"name": "critical", "sampling_rate": 0.5},
    {"name": "standard", "sampling_rate": 0.2},
    {"name": "debug", "sampling_rate": 0.05}
  ],
  "slis": {
    "cache_hit_rate": {
      "target": 0.82,
      "error_tolerance": 0.02
    },
    "artifact_reuse_rate": {
      "target": 0.78,
      "error_tolerance": 0.02
    }
  }
}
```

- `layers` 也可写成“层名 -> 采样率”的对象；
- `sampling_rate` 必须属于 `(0, 1]`；
- 层名不得重复；
- 配置声明的层与日志中出现的层必须完全一致；
- 任何层相关校验失败都会返回 `E_LAYER` 并携带具体 `layer`，整批不装载；
- 两个 SLI 都必须声明；`error_tolerance` 作为评审参数随快照保存。

日志文件既可以是每行一个 JSON 的 `.jsonl`，也可以是顶层 JSON 数组。每行至少包含：

```json
{
  "request_id": "req-critical-000001",
  "layer": "critical",
  "sampled": true,
  "cache_hit": true,
  "artifact_reuse": true
}
```

## 统计口径

对层 `h`，采样率为 `π_h`，采样样本数为 `n_h`：

```text
估计请求量   N̂_h = n_h / π_h
归一层权重   q_h = N̂_h / Σ_{h: n_h>0} N̂_j
层内命中比例 r_h
点估计       θ = Σ_h q_h r_h = Σ_h (命中样本 HT 权重) / Σ_h N̂_h
```

零样本层记 `N̂_h = 0`、贡献份额 `0`，且不参与归一；输出标记为“无观测层”，区间标记“仅由其余层支撑”。有观测时所有 `q_h` 之和在 `1e-9` 容差内等于 `1`。

层内样本方差为：

```text
s_h² = n_h * r_h * (1-r_h) / (n_h-1)     (n_h > 1)
s_h² = 0                                 (n_h <= 1)
```

方差贡献与标准误为：

```text
c_h = q_h² * s_h² / n_h
SE  = sqrt(Σ_h c_h)
```

零样本层不贡献方差。置信水平 `c` 使用正态近似：

```text
z    = Φ⁻¹(1 - (1-c)/2)
low  = max(0, θ - z * SE)
high = min(1, θ + z * SE)
```

三值判定使用严格边界，区间端点恰好等于阈值时不会被提升为“越界”或“未越界”：

```text
low  > threshold  -> 越界
high < threshold  -> 未越界
否则               -> 证据不足
```

证据不足时不输出放行或拦截结论。

## 补充采样建议

对证据不足的 SLI，优先定位 `c_h` 最大的可观测层。保持其他层采样率、权重与样本不变，按该层估计请求量 `N̂_h` 预测提高采样率后的样本数，并对 `[当前采样率, 1]` 做单调二分搜索，直到：

```text
z * 预测SE < |θ - threshold|
```

输出建议层、目标采样率、预测半宽、阈值距离、预估新增有效样本数，并明确说明不调整其他层的原因。若仅提高主导层到 100% 仍不能收敛，则输出 `reachable: false`，不做虚假承诺。

## SQLite 快照

默认库文件为根目录的 `font_preview_snapshots.sqlite3`。表包括：

- `snapshots`：运行 ID、配置版本、置信水平、输入摘要、配置快照；
- `layer_normalisations`：逐层 HT 权重、估计请求量、贡献份额、加权命中/复用计数；
- `sli_estimates`：点估计、标准误、区间、阈值、三值判定与主导层；
- `layer_estimates`：逐 SLI 的层内比例、方差贡献、作用方向与判定角色；
- `sampling_recommendations`：目标采样率、预测半宽、新增样本数与理由。

所有表写入位于同一 `BEGIN IMMEDIATE ... COMMIT` 事务中。任一插入失败都会 `ROLLBACK`，不会留下半条判定记录；测试中通过 SQLite trigger 强制中途失败验证了这一点。

`compare` 按版本读取最新一次运行并给出旧/新区间、阈值、判定及 `verdict_changed`。相同版本重复运行时保留多次运行记录，读取时取该版本最新的 `run_id`。

## 本地样本

- `samples/manual/`：28 条手工小样本，用于核对加权命中率、标准误和区间；
- `samples/basic-v1/`、`samples/basic-v2/`：固定种子生成的 v1/v2 配置变更样本；
- `samples/zero-sample-layer/`：`debug` 层零样本；
- `samples/all-miss-layer/`：`debug` 层全未命中；
- `samples/missing-config-layer/`：日志有 `debug`、配置故意缺 `debug`，用于 `E_LAYER` 验收；
- `samples/specs/`：上述样本的生成参数。

手工样本的缓存命中率核对值：

```text
critical: n=6, π=0.5, N̂=12, 5 次命中 -> HT 命中计数 10
standard: n=4, π=0.25, N̂=16, 1 次命中 -> HT 命中计数 4
θ = (10 + 4) / (12 + 16) = 0.5
```

置信水平 0.95 时，标准误为 `0.15971914124998496`，区间为
`[0.18695623550836382, 0.8130437644916362]`。

## 测试覆盖

`tests/test_font_preview_stats.py` 覆盖：

- 重复层、非法采样率、缺失层、额外层、配置缺层均以 `E_LAYER` 整批拒绝；
- 同参数两次生成的 `config.json` 与 `logs.jsonl` 逐字节一致；
- 零样本、全未命中、缺配置层三种异常形态；
- 手工 HT 点估计、归一权重、标准误、区间及 `[0,1]` 截断；
- 阈值严格大于/小于、端点重合、阈值位于区间内部的判定；
- 逐层方差贡献、主导层与补充样本建议；
- SQLite 中途写入失败整体回滚；
- 按版本读取、并列比较与诊断视图。
