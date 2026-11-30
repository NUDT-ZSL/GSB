# 体操训练帧全景融合内核

该项目把实例分割掩码/分数与语义概率图逐像素融合为可逆的全景标签，并提供跨帧实例编号沿用、冲突清单、不可数区域占比和独立参考器。实现仅依赖 Python 3、NumPy 和 Pillow，不访问网络，输出在相同输入与参数下可重复。

## 环境

```bash
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install -r requirements.txt
```

已验证环境为 Linux/WSL Ubuntu、Python 3.14、NumPy 2.5 和 Pillow 13。

## 快速运行

仓库已包含固定种子 `20261130` 生成的 5 帧合成输入：

```bash
python3 -m panoptic_fusion build \
  --manifest fixtures/frames.json \
  --categories fixtures/categories.json \
  --output artifacts/run \
  --overwrite \
  --verify-reference
```

`--verify-reference` 会在构建后用独立逐像素参考器复核所有已处理帧，并写入 `reference_check.json`。也可单独复核已有结果：

```bash
python3 -m panoptic_fusion verify \
  --manifest fixtures/frames.json \
  --categories fixtures/categories.json \
  --output artifacts/run
```

运行测试：

```bash
python3 -m unittest discover -s tests -v
```

若要重新生成固定种子合成输入：

```bash
python3 scripts/generate_fixture.py
```

## 输入约定

所有相对路径均相对于引用它们的 JSON 文件所在目录。帧严格按 `frames` 数组顺序处理，不按帧号排序。

### 类别清单

```json
{
  "palette": [[220, 50, 47], [245, 160, 45], [36, 145, 83]],
  "countable": [
    {
      "name": "athlete",
      "category_id": 1,
      "semantic_index": 0,
      "color_index": 0
    }
  ],
  "uncountable": [
    {
      "name": "mat",
      "category_id": 10,
      "semantic_index": 1,
      "color_index": 1
    }
  ]
}
```

- `category_id` 是全景类别编号，必须在 `1..65535` 内且唯一。
- `semantic_index` 是语义概率图通道号，必须从 0 开始连续覆盖全部类别。
- `color_index` 是调色板索引，必须唯一；存在 `palette` 时，索引集合和 RGB 颜色须完全对应。
- 可数类别可分配实例号；不可数类别只保留类别号，实例号恒为 0。
- 也接受顶层 `categories` 列表、`things`/`stuff` 分组及条目内 `countable`/`is_thing` 标记，但规范格式如上。

### 帧清单

```json
{
  "frames": [
    {
      "frame_id": "routine_a_000",
      "sequence_id": "routine_a",
      "image": "images/routine_a_000.png",
      "instances": "instances/routine_a_000.json",
      "scores": "instances/routine_a_000_scores.json",
      "semantic": "semantic/routine_a_000.npy",
      "semantic_categories": ["athlete", "mat"]
    }
  ]
}
```

- `frame_id` 同时用作输出文件名，必须是不含路径分隔符的安全字符串。
- `sequence_id` 用于限定跨帧轨迹关联范围。
- `image` 只用于确认帧尺寸；文件名中的帧号不能绕过类别/通道一致性校验。
- `semantic_categories` 可选。提供时逐通道校验名称/编号/色彩索引与类别清单一致。
- `scores` 可选。未提供时每个实例对象必须自带 `score`。

### 实例文件与分数

实例文件：

```json
{
  "frame_id": "routine_a_000",
  "instances": [
    {
      "instance_id": "a_athlete",
      "category": "athlete",
      "category_id": 1,
      "color_index": 0,
      "mask": "../masks/routine_a_000_a_athlete.png"
    }
  ]
}
```

分数文件可以是 `{"a_athlete": 0.95}` 形式的 JSON 对象，也可以是按实例顺序排列的 JSON 列表、NumPy 数组或 NPZ 的 `scores` 键。实例掩码支持 PNG、`.npy` 或含 `mask` 键的 `.npz`，非零为有效像素。可选 `bbox: [x, y, width, height]` 支持裁剪掩码；越界会被拒绝。

### 语义概率图

规范输入是形状为 `H x W x C` 的 `.npy` 浮点数组；也支持含 `probabilities`/`prob`/`semantic` 键的 `.npz`、通道优先的 `C x H x W` 数组，以及每通道一张灰度图的 JSON 路径列表。`H/W` 必须与帧图一致，`C` 必须与统一类别空间的通道数一致。

## 融合规则

每个实例先计算：

```text
coverage_pixels = count(mask != 0)
semantic_probability_mean = mean(P[y, x, instance_class_channel] for mask pixels)
confidence = clip(instance_score * semantic_probability_mean, 0, 1)
```

候选人按 `confidence` 降序、`score` 降序、实例文件出现顺序升序裁决。每个像素由覆盖它的最高优先级实例获胜。

当最高优先级实例类别与语义 argmax 类别不同时：

- `confidence >= --confidence-threshold`：保留实例，依据为 `instance_confidence`；
- `confidence < --confidence-threshold`：回退到语义类别，依据为 `semantic_fallback_low_confidence`；
- 多个实例覆盖同一点时，依据为 `instance_overlap_priority`；若同时发生低置信回退，回退依据优先。

冲突清单 `conflicts.jsonl` 逐行记录每个冲突像素。只要出现“实例类别与语义 argmax 不一致”或“多个实例覆盖同一点”就会记录，因此重叠实例的身份裁决也可追溯。每条记录包含全部覆盖实例候选、语义候选、获胜方、最终类别/实例号、`basis` 和 `conflict_types`。同一帧统计中的 `conflict_pixels` 等于该帧 JSONL 行数；`semantic_conflict_pixels` 和 `instance_overlap_pixels` 分别对账 `semantic_label_mismatch` 与 `instance_overlap`。

## 全景编码

`panoptic/<frame_id>.npy` 是无损 `uint32` 标签：

```text
panoptic_label = (category_id << 16) | instance_id
category_id    = (panoptic_label >> 16) & 0xFFFF
instance_id    = panoptic_label & 0xFFFF
```

`instance_id == 0` 表示只有类别、没有可数实例，例如不可数类别或回退后的纯语义像素。`panoptic/<frame_id>_label.png` 以 big-endian RGBA 字节无损保存同一 `uint32` 标签，`panoptic/<frame_id>_color.png` 是彩色可视化，不可数掩码另存于 `uncountable/`。

反向还原命令：

```bash
python3 -m panoptic_fusion decode \
  --label artifacts/run/panoptic/routine_a_000.npy \
  --categories fixtures/categories.json \
  --output artifacts/run/routine_a_000_decoded.npz
```

Python API 为 `encode_panoptic`、`decode_panoptic` 和 `decode_panoptic_names`。

## 跨帧编号

关联仅在同一 `sequence_id` 和同一类别内进行。帧间实例的包含重叠为：

```text
overlap = |current_mask ∩ previous_mask| / min(|current_mask|, |previous_mask|)
```

按 overlap 与 IoU 降序贪心匹配；达到 `--association-overlap-threshold`（默认 0.1）才复用原全景实例号。轨迹号格式为 `T000001`，数值实例号在整次运行内不复用。

`tracking.json` 包含轨迹编号映射、每帧源实例号、重叠分数、轨迹断裂和编号变化事件：

- `track_missing`：轨迹在某一帧缺失；
- `track_gap_reused`：缺失至少一帧后以原号复现，计入断裂；
- `association_rejected_low_overlap`：有重叠但低于阈值，导致新号，计入断裂和编号变化；
- `prior_track_occupied`、`category_change_blocked`、`source_instance_id_changed`：供排查关联歧义。

`cross_frame_stats.json` 的 `totals.track_breaks`、`totals.track_id_changes` 与 `tracking.json` 及逐帧 `tracking` 字段相加一致。

## 输出

```text
<output>/
  category_space.json        规范化的统一类别空间
  instance_mappings.json     仅可数实例的编号映射与融合统计
  panoptic/                  原始标签 NPY、无损标签 PNG、彩色 PNG
  uncountable/               不可数联合掩码 NPZ/PNG 与逐类占比 JSON
  conflicts.jsonl            逐像素冲突清单
  conflict_report.json       冲突清单的逐帧汇总
  tracking.json              轨迹映射与完整事件
  cross_frame_stats.json     跨帧一致性、像素和冲突统计
  errors.jsonl / errors.json 逐帧业务错误
  mapping_failures.jsonl     类别映射失败记录
  reference_check.json       可选独立参考器核对结果
```

`instance_mappings.json` 的每条记录包含 `coverage_pixels`、`semantic_probability_mean`、`confidence`、`winner_pixels`、`overlap_winner_pixels`、`semantic_fallback_pixels` 和 `final_pixels`。`final_pixels` 可按输出标签中的实例号逐项计数核对；`uncountable_by_category[].pixel_count/fraction` 可按最终类别逐项计数核对。

## 错误与原子性

业务错误以稳定错误码写入 stderr，并记录到 `errors.json` / `errors.jsonl`。当前帧不会提交任何全景产物；此前成功帧保持不变，后续帧继续处理。

| 错误码 | 含义 |
| --- | --- |
| `PF-001` | 输入 JSON、路径或运行参数格式错误 |
| `PF-002` | 类别名称/编号/颜色/通道无法映射，帧被跳过 |
| `PF-003` | 实例掩码尺寸不符、越界或不可读 |
| `PF-004` | 语义概率图尺寸/通道/数值非法 |
| `PF-005` | 实例 ID、分数、空掩码等实例负载非法 |
| `PF-006` | 输出目录非空且未指定 `--overwrite` |
| `PF-007` | 类别空间内部不唯一或不连续 |

退出码：`0` 全部成功；`2` 全局输入/输出错误；`3` 部分帧跳过；`4` 独立参考核对失败。

## 独立参考器

`panoptic_fusion/reference.py` 使用独立的嵌套逐像素循环，不调用融合内核。它根据输入重新计算实例置信度、遮挡优先级、语义回退、全景标签、实例像素计数、冲突集合和不可数掩码，并与持久化结果逐像素及逐项比较。合成验收用例包含多人重叠、身体部件覆盖、器械交界、低置信回退、不可数区域，以及一帧缺失后复现的轨迹断裂。
