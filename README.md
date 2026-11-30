# 扫描版论文图表与表格结构提取

该项目批量处理扫描版学术论文页面，完成以下工作：

- 从页面图像与 OCR 文字行框检测 `table` / `figure` 区域，输出置信度并按面积、长宽比过滤正文误聚框。
- 融合表格线检测、水平/垂直投影与 OCR 行位置，恢复行列网格和合并单元格跨度。
- 根据列数、表头文字相似度、归一化列宽判断跨页续表，仅合并不一致阈值的续页。
- 识别跨列标题行与跨行分组标签，输出不重复展开且可按列对齐的数据。
- 将图表标题与区域配对，并把正文中的 `Figure 1`、`Table 2` 等引用写成可追溯报告。
- 缺失表格线时利用相邻 OCR 行间距补全边界，并标记 `structure_method: "inferred"`。
- 同一页面的多种压缩质量分别运行，再校验区域 IoU、表格行列结构与续表结论是否稳定。
- CLI 批处理过程中，单个样本错误只写入 `errors.json`，不会中断其他页面。

## 环境

Python 3.10+，依赖仅为 Pillow 与 NumPy。

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

当前仓库已包含可直接运行的合成样本，也提供生成脚本：

```bash
python scripts/generate_samples.py
```

样本集包含 3 个逻辑页面、3 个压缩版本、3 个图表、1 个跨 3 页长表、1 个普通表格、1 个表头不一致的“伪续表”，并带合并单元格和缺失横线。

## 运行

```bash
python -m paper_extract \
  --input samples/demo_paper \
  --output outputs/demo
```

也可使用兼容入口：

```bash
python extract.py --input samples/demo_paper --output outputs/demo
```

常用参数：

```bash
python -m paper_extract \
  --input samples/demo_paper \
  --output outputs/demo \
  --config config.example.json \
  --primary-quality original \
  --header-similarity-threshold 0.72 \
  --header-width-tolerance 0.2 \
  --line-dark-threshold 190 \
  --strict
```

`--strict` 表示只要出现样本级错误，进程返回码为 1；业务错误本身仍会写入文件，批处理不会因此中断。

## 输入格式

推荐在样本根目录放置 `manifest.json`：

```json
{
  "paper_id": "demo_paper",
  "pages": [
    {
      "sample_id": "page_001",
      "logical_page_id": "page_001",
      "sequence": 1,
      "quality": "original",
      "image": "pages/page_001.png",
      "ocr": "ocr/page_001.json",
      "captions": "captions/page_001.json"
    }
  ]
}
```

- `logical_page_id` 相同的不同 `quality` 条目视为同一页的压缩版本。
- 同一论文的各质量版本应覆盖相同逻辑页；主输出使用 `primary_quality`，通常为 `original`。
- `captions` 也可直接写成标题候选数组，或使用 `caption_candidates` 内联字段。
- 没有 manifest 时，程序会递归查找图片，并尝试加载同名 `.ocr.json`、`.captions.json` 或 `ocr/`、`captions/` 下的同名文件。
- 图片支持 PNG、JPEG、TIFF、BMP、WebP。

OCR 文件示例：

```json
{
  "page": {"width": 1000, "height": 1400},
  "lines": [
    {
      "id": "line_001",
      "text": "Table 1 reports the ablation results.",
      "bbox": [80, 108, 539, 126],
      "confidence": 0.99
    }
  ]
}
```

标题候选示例：

```json
{
  "candidates": [
    {
      "id": "caption_tab_1",
      "type": "table",
      "text": "Table 1. Ablation results.",
      "bbox": [220, 575, 700, 599],
      "confidence": 0.99
    }
  ]
}
```

边界框统一采用 `[x0, y0, x1, y1]`。也兼容 `left/top/right/bottom` 与 `x/y/width/height` 对象。

## 输出

每次成功批处理会原子写入以下文件：

| 文件 | 内容 |
| --- | --- |
| `regions.json` | 主质量版本的图表区域、类别、置信度、标题匹配依据及被过滤候选 |
| `cells.json` | 每页表格实例的行列边界、全部单元格、跨度、表头行和推断标记 |
| `merged_tables.json` | 合并后的逻辑表、统一表头、对齐数据、原页片段及续表判定证据 |
| `citation_report.json` | 标题候选、图表区域、正文引用编号及双方坐标的关联报告 |
| `quality_consistency.json` | 各压缩版本的区域 IoU、行列结构及续表判定一致性 |
| `errors.json` | 未阻断批处理的样本级业务错误 |
| `run_summary.json` | 批量统计、输出索引、耗时和质量一致性结论 |

表格单元格示例：

```json
{
  "row": 3,
  "col": 0,
  "rowspan": 2,
  "colspan": 1,
  "bbox": [120, 740, 300, 830],
  "text": "Group A",
  "is_header": false
}
```

逻辑表同时提供：

- `header`：只保留一次的统一表头，以二维数组表示。
- `data`：按列对齐的数据行；合并单元格只在锚点列写入文字，被覆盖位置为 `null`，不重复展开。
- `cells` / `merged_data_cells`：保留每个片段的物理坐标、行列跨度和逻辑行号。
- `segments`：每个跨页片段对应的原表实例、页码、结构方法和推断线数量。

## 处理策略

1. **线检测**：逐行/逐列扫描暗像素连续段，合并抗锯齿边缘，得到水平与垂直线段。
2. **表格候选**：按横向重叠和行间距聚类水平线，结合竖线数量、规则性与面积/长宽比生成候选。
3. **标题配对**：根据标题与表格/图形区域的方向、间距、横向重叠和标题编号计算匹配置信度。
4. **图形区域**：移除 OCR 文字像素后寻找与标题相邻的连通图形墨迹范围，避免把相邻正文行并入图表。
5. **网格恢复**：表格线位置与 OCR 行/列间隙共同投票；检测不到的界线按相邻文字行间距补全。
6. **合并单元格**：逐条内部边检查线段覆盖率，用并查集合并缺失边界两侧的网格单元。
7. **续表判定**：要求列数相同、列文字相似度达标、归一化列宽达标；存在标题编号时还要求编号一致。
8. **引用报告**：用 `Figure/Fig./图` 与 `Table/Tab./表` 编号正则提取正文引用，并排除标题行、表格内部文字。

## 业务错误码

| 错误码 | 含义 |
| --- | --- |
| `E_MISSING_IMAGE` | 页面图片不存在 |
| `E_IMAGE_DECODE` | 图片无法解码 |
| `E_MISSING_OCR` | 页面未提供 OCR 文件或文字行 |
| `E_INVALID_OCR` | OCR JSON 无法解析 |
| `E_INVALID_CAPTIONS` | 标题候选 JSON 无法解析 |
| `E_INVALID_MANIFEST` | manifest 结构或路径无效 |
| `E_INVALID_CONFIG` | 配置项非法 |
| `E_PAGE_PROCESSING` | 单页处理中的未预期错误 |

## 验收

对仓库内合成样本运行：

```bash
python -m paper_extract --input samples/demo_paper --output outputs/demo
python -m paper_extract.evaluation \
  --truth samples/demo_paper/ground_truth.json \
  --outputs outputs/demo \
  --output outputs/demo/evaluation_report.json
```

也可使用 `python evaluate.py ...`。当前样本结果：

| 指标 | 结果 |
| --- | --- |
| 区域框平均 IoU | `0.9925` |
| 区域框最小 IoU | `0.9883` |
| 表格单元格结构准确率 | `5/5 = 1.0` |
| 续表合并 Precision / Recall / F1 | `1.0 / 1.0 / 1.0` |
| q45、q85 压缩版本一致性 | `true` |

运行回归测试：

```bash
python -m unittest discover -s tests -v
```

测试覆盖合并单元格、跨页续表、错误码隔离、压缩一致性、引用追踪和验收指标。
