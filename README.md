# 界面控件恢复内核

从本地应用截图中恢复交互控件的边界框、类别、四类独立状态、同层分组和置信度。
实现只依赖 NumPy 与 Pillow，不使用网络、OCR 服务或外部模型。

## 环境与快速开始

```bash
python3 -m pip install -r requirements.txt

python3 detect_ui.py \
  --images samples/images \
  --classes samples/classes.json \
  --config samples/config.json \
  --output results.json \
  --review-output review.json \
  --write-thumbnails
```

入口也支持位置参数和 `main.py`：

```bash
python3 main.py samples/images samples/classes.json results.json
```

仓库附带固定种子样本生成器，可重建覆盖浅/深色、100%/150%、悬停遮罩、
粘连按钮、禁用+焦点并存和重复表单行的验收样本：

```bash
python3 generate_samples.py samples
python3 -m unittest discover -s tests -v
```

## 命令行

| 参数 | 说明 |
| --- | --- |
| `-i, --images, --image-dir, --screenshots, --screenshot-dir` | 截图目录，递归查找 PNG/JPEG/BMP/WebP/TIFF |
| `-c, --classes, --class-dictionary, --class-dict, --dictionary` | 四类控件词典 JSON |
| `-o, --output` | 结构化结果 JSON，默认 `ui_recovery_result.json` |
| `--review-output` | 可选，单独输出低置信复核清单 |
| `--config` | 阈值、归一化基准、主题参数等配置 |
| `--truth` | 可选，只做离线评估，不参与推理 |
| `--image` | 可选，可重复；只处理目录内指定相对路径 |
| `--confidence-threshold` | 覆盖复核阈值 |
| `--base-width`, `--base-height` | 覆盖归一化基准尺寸 |
| `--write-thumbnails` | 在结果文件旁写出低置信控件裁剪图 |

类别词典至少包含 `button`、`input`、`dropdown`、`checkbox`，也识别
`text_input`、`select`、`combo_box` 等常见别名。词典模板可提供
`aspect_ratio`、`marker`、`fill` 与模板颜色；缺失必需类别会返回 `UI-E002`。

## 输出

顶层包含 `images`、`conflicts`、`review` 和 `summary`。每张截图包含：

- `controls`：仅四类可交互控件，不混入标签、文字或已忽略候选。
- `rows` / `groups`：同层表单行。每行只产生一个组，`category_sequence`
  与行内控件顺序一致；标签作为 `element_sequence` 中的非控件元素绑定到右侧控件。
- `ignored_candidates`：被判为文字/弱矩形等非控件的候选及原因。

控件对象同时报告三种位置：

```json
{
  "id": "form_light_100:001",
  "name": "r01_c01",
  "category": "input",
  "bbox": [251, 133, 368, 42],
  "bbox_normalized": [0.1961, 0.1663, 0.2875, 0.0525],
  "bbox_reference": [251.0, 133.0, 368.0, 42.0],
  "states": {
    "enabled": true,
    "disabled": false,
    "selected": false,
    "focused": false
  },
  "confidence": 0.82
}
```

`bbox_normalized` 按源图宽高归一化，跨 100%/150% 版本匹配使用该字段。
`bbox_reference` 按配置的 `normalization.base_width/base_height` 换算。

状态证据位于 `state_evidence`。禁用和焦点使用不同通道：

- 禁用：边框对比、场景相对边框强度、表面色差、局部灰度与墨迹对比。
- 焦点：外环强调色占比、边框高亮带宽、外环对比与边框饱和度。

两者可同时为真，输出中另含 `independent_from_focus` /
`independent_from_disabled`，说明没有用单一分数互相推断。

每个控件还报告：

- `overlay`：估计的遮罩透明度和颜色；检测到中性表面遮罩时会先还原再分类。
- `candidate`：候选来源、区域质量、是否由粘连切分产生及切分面积覆盖。
- `classification`：四类得分、概率和类别判别裕度。
- `confidence_parts`：区域特征、类别裕度、状态裕度与惩罚项。

`review.items` 按置信度升序排列，包含控件编号、归一化缩略位置和主要不确定原因；
启用 `--write-thumbnails` 时还包含 `thumbnail_path`。

跨主题/缩放版本按 `bbox_normalized` 和 IoU 匹配。类别或任一状态不一致时，
`conflicts` 输出冲突条目的全部版本值及 `reported_not_silently_selected`，
同时在相关控件的 `conflicts` 中登记冲突 ID。

## 业务错误码

错误以单行 JSON 写入 stderr，并返回非零退出码：

| 错误码 | 含义 | 退出码 |
| --- | --- | --- |
| `UI-E001` | 截图目录不存在、目录为空或指定截图缺失 | 2 |
| `UI-E002` | 类别词典缺失、不可读或缺少必需类别 | 2 |
| `UI-E003` | 图片宽、高或总像素超过配置上限 | 4 |
| `UI-E004` | 配置或真值 JSON 非法 | 2 |
| `UI-E005` | 图片无法解码 | 2 |
| `UI-E006` | 结果文件无法写入 | 6 |

## 配置示例

```json
{
  "normalization": {"base_width": 1280, "base_height": 800},
  "limits": {"max_width": 10000, "max_height": 10000, "max_pixels": 60000000},
  "thresholds": {
    "edge_percentile": 79,
    "contrast_floor": 13,
    "adhesion_min_line_ratio": 0.62,
    "version_match_iou": 0.42
  },
  "theme": {
    "light": {
      "accent": [31, 111, 235],
      "overlay_colors": [[255, 255, 255]]
    },
    "dark": {
      "accent": [89, 166, 255],
      "overlay_colors": [[255, 255, 255]]
    }
  },
  "review": {"confidence_threshold": 0.64}
}
```

配置会与默认值深合并；示例中的 `overlay_colors` 可配置半透明遮罩候选颜色。

## 实现要点

1. Sobel 边缘、颜色/局部对比和连通域共同产生候选，并对候选框吸附到附近最强边缘线。
2. 内部垂直/水平断裂线用于切分粘连控件；子框必须是四边有支撑的矩形，
   切分后面积覆盖记录在 `split_area_coverage`，低于配置阈值则放弃切分。
3. 形状比例、主色、边框梯度、内容对齐和右侧紧凑标记共同完成四类模板评分。
4. 状态只在最终边界框内部及外环采样，保证证据与框对齐。
5. 置信度不是常数：

```text
confidence = 0.34 * region_quality
           + 0.38 * category_margin
           + 0.28 * state_margin
           - split/overlay penalty
```

静态截图没有可恢复值语义，因此 `selected` 仅对复选框使用标记区与强调色证据；
其他类别报告为 `false`，并在证据中标记 `not_applicable_static_non_checkbox`。
