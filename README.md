# Streetscene 街巷体块重建与多视图一致性核验

本项目把中文街巷访谈中的自然语言空间描述转换为可查看的确定性三维体块场景，输出多视角颜色图、浮点深度图、相邻视角重投影一致性报告、要素覆盖清单和独立参考核验报告。实现仅依赖 Python 3.10+ 与 NumPy，不访问外部数据或在线服务。

## 环境与运行

```bash
python3 -m pip install -r requirements.txt
python3 -m streetscene generate-samples --output-dir samples --seed 2026
python3 -m streetscene run samples/sample_clean.txt \
  --output-dir out --seed 2026 \
  --views north,south,east,west \
  --width 320 --height 240 --fov 60 \
  --depth-threshold 0.25 --min-region-pixels 12
```

也可以安装为命令行脚本：

```bash
python3 -m pip install -e .
streetscene run samples/sample_clean.txt --output-dir out --seed 2026
```

单输入批次可直接使用源码目录中的 `streetscene.py`：

```bash
python3 streetscene.py run samples/sample_clean.txt --output-dir out --seed 2026
```

### 批量输入与失败隔离

`run` 接受位置参数或重复 `--input`，目录会自动展开 `.txt/.md`：

```bash
python3 -m streetscene run interviews/ --output-dir out --seed 7
python3 -m streetscene run good.txt bad.txt --output-dir out --seed 7
```

一份文本解析失败只记入 `batch_report.json` 的 `failures`，其余文本继续处理。成功项仍有完整产物；有成功项但存在失败项时退出码为 `4`。

### 视角名称

支持 `north`、`south`、`east`、`west`、`top`、`overview`、`street_west`、`street_east`、`street_south`、`street_north` 以及中文别名（北/南/东/西、俯视/俯瞰、街口/街尾等）。视角顺序决定“相邻视角”的重投影配对顺序。默认视角为 `north,south,east,west`。

## 输出

单输入时产物直接写入输出目录；多输入时每个样本写入 `<序号>_<sample_id>/`。主要文件：

```text
out/
  batch_report.json                 批次状态、退出码、业务码、失败项
  batch_failures.json               失败项逐条清单
  report.json                       单样本运行摘要
  space_elements.json               结构化空间要素表（另写 elements.json）
  conflicts.json                    互斥区间/走向的双侧取值与取舍策略
  scene.json                        场景表示（坐标、体块、地面分区、对象表）
  blocks.json                       体块参数清单
  ground_zones.json                 地面材质布局
  consistency.json                  相邻视角双向重投影偏差与矛盾区域
  consistency/                      覆盖率/误差/阈值/区域/来源物体掩膜 .npy
  coverage.json                     要素覆盖、端点歧义、冲突取舍追溯、真值校验
  truth_validation.json             标注真值核对结果
  reference_blocks.json             独立参考生成器体块
  reference_report.json             主流程 vs 参考逐视角深度和区域一致性
  reference/                       参考深度图、有效掩膜、物体编号、直接差异掩膜
  depth_metadata.json               全视角深度单位、裁剪面、语义
  views/
    cameras.json                    完整内外参、FOV、画幅、裁剪面、重放配方
    palette.json                    材质编号与 RGB 调色板
    object_catalog.json             深度/物体编号索引到建筑或地面的映射
    <view>/
      camera.json                   该视角可独立重放记录
      color.png                     材质编号着色颜色图
      depth.npy                     float32 深度图（米）
      valid_mask.npy                bool 有效命中掩膜
      object_id.npy                 int32 物体编号
      material_id.npy               int16 材质编号
      depth_metadata.json           近远裁剪面与深度单位说明
```

深度值语义为**相机空间 z 深度**（沿相机前向轴，单位米），不是欧氏射线长度。未命中或超出裁剪面的背景像素写入远裁剪面值，必须结合 `valid_mask.npy` 使用。材质颜色与 `palette.json` 中 `rgb` 一致。

## 空间要素与冲突

要素表使用沿街局部坐标 `(s,t)`：`s` 沿街道轴向增加；`t` 为横向，东西向街道正 `t` 为北，南北向街道正 `t` 为东。世界坐标约定为 `x` 向东、`y` 向上、`z` 向北。

每项要素包含：

- 唯一编号、类型、所在街道、侧向、来源条目标号与原文片段；
- 层数、进深、面宽、退让、间距等区间，以及材质/开放空间类别；
- 同要素互斥区间时保留全部来源侧，分配 `CFxxx` 冲突编号并记录来源条目；
- 固定种子下的稳定取舍记录（`selected_variant_id`、选中区间、实际场景采样值），不做静默均值合并。

街道走向前后矛盾同样保留 `EW` / `NS` 两侧并分配冲突编号。材质缺失标记为 `AMBxxx`，场景以 `unknown` 材质编号 `0` 占位，不推断真实材质。

### 确定性规则

所有随机取舍使用 `seed + 要素编号 + 参数` 的 SHA-256 稳定分数，不使用进程随机哈希。同一输入、种子、视角和画幅下重跑，所有 JSON、PNG、NPY 字节一致。

## 重投影一致性

对视角列表中每一对相邻视角做双向检查：

1. 由源视角深度和内外参反投影到世界坐标；
2. 投影到目标视角，与目标视角实际相机 z 深度逐像素比较；
3. 输出平均、中位、P95、最大值、分布分位数和超阈值比例；
4. 对超阈值像素做四连通区域编号，给出目标视角像素包围盒/中心；
5. 结合两端 `object_id.npy`，把区域归因到具体建筑编号或地面分区编号，并给出主导物体。

`--depth-threshold` 与 `--min-region-pixels` 可调整矛盾阈值及最小报告区域。
超阈值区域同时包含真实几何不一致与视角间遮挡/可见面切换；报告中的源/目标物体编号和
`dominant_target_object` 用于区分“同一建筑深度矛盾”与“不同建筑/地面的遮挡边界”。

## 覆盖清单与真值

`coverage.json` 包含：

- `covered_elements`、`partial_elements`、`missing_elements`；
- `partial_endpoint_elements`：场景只取到描述区间端点时的逐项歧义；
- `range_realization_ambiguities`：区间被实现为单点值的覆盖限制；
- `material_ambiguities`：来源材质缺失及占位材质；
- `conflicted_elements`：每个冲突编号的两侧保留值、选中侧、实际采样值和场景对象字段；
- `truth_validation`：与标注真值的要素 ID、区间、材质缺失、冲突双侧值/选中值、街道走向和覆盖结果核对。

标注文件自动查找顺序：`<stem>.txt` 同目录下的 `labels/<stem>.json`、`<stem>.labels.json`、`<stem>.truth.json`。也可用 `--truth-dir` 或 `--no-truth` 控制。

## 样本与退化注入

```bash
python3 -m streetscene generate-samples --output-dir samples --seed 2026
```

默认生成：

- `sample_clean.txt`：干净基准；
- `sample_interval_conflict.txt`：建筑进深与层数互斥区间；
- `sample_direction_conflict.txt`：街道东西/南北走向矛盾；
- `sample_material_missing.txt`：建筑与开放空间材质缺失。

每份样本在 `samples/labels/<sample_id>.json` 写出独立标注真值。自定义退化样本：

```bash
python3 -m streetscene generate-samples --output-dir custom \
  --seed 99 --name my_sample \
  --degradations interval_conflict,street_direction_conflict,material_missing
```

## 独立参考核验

`streetscene/reference.py` 不调用主 builder 的排布代码，也不使用主 ray-caster：它从同一要素表和固定种子独立重采样、分组排布，并用独立光线-盒体/地面求交渲染参考深度。`reference_report.json` 给出：

- 每个视角主流程与参考的深度偏差分布、有效掩膜差异和逐像素最大误差；
- 体块中心、尺寸、朝向、层数和材质逐字段比较；
- 主流程与参考各自计算出的相邻视角矛盾区域掩膜对比（IoU、计数、是否一致）；
- 总判定 `passed`。

## 错误码

| 退出码 | 业务错误码 | 含义 |
|---|---|---|
| 0 | `OK` | 全部成功 |
| 2 | `E_INPUT_MISSING` / `E_ARGUMENT_INVALID` | 无输入、输入路径缺失或参数缺失 |
| 3 | `E_VIEW_*` | 视角名称、数量、画幅、FOV、裁剪面或阈值越界 |
| 4 | `E_PARTIAL_PARSE_FAILURE` | 批次部分失败，成功项仍已写入 |
| 5 | `E_NO_VALID_INPUT` | 批次没有可处理成功的输入 |
| 6 | `E_OUTPUT_FAILURE` | 输出写入失败 |
| 10 | `E_INTERNAL` | 未预期的内部错误 |

错误信息同时以 JSON 输出到标准输出，并尽量写入输出目录的 `run_error.json`。

## 测试

```bash
python3 -m unittest discover -s tests -v
```

测试覆盖样本真值、冲突双侧保留、端到端渲染、独立参考零深度差、同种子字节复现、批量失败隔离和 CLI 错误码。

