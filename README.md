# 水轮机过流表面空蚀实例检修组件

本组件在单机离线运行，仅依赖 Python 3、NumPy 与 Pillow。它使用固定种子合成水轮机过流部件表面灰度图像和内嵌实例真值，随后完成逐实例空蚀掩码分割、形态类型判定、严重等级划分、部件汇总与检修优先级排序、跨视角重复实例合并、低置信复核清单和独立真值参考校验。

## 快速开始

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# 固定种子生成 sample_output，并立即检查、分级和落盘
python3 run.py --workers 4

# 回读并校验全部持久化结果
python3 run.py --verify-only --output sample_output
```

入口默认读取项目根目录的 `config.json`。处理已有图像与 `dataset.json` 时可跳过生成：

```bash
python3 run.py \
  --config config.json \
  --dataset-root sample_output \
  --output sample_output \
  --no-generate \
  --workers 4
```

也可通过模块入口运行：

```bash
python3 -m cavitation_inspector --workers 4
```

## 样本与输出结构

`python3 run.py` 会在 `sample_output/` 下生成图像、真值、逐视角结果和部件级汇总：

```text
sample_output/
  dataset.json
  generator_config.json
  images/<part>__<view>.png
  truth/
    <part>__<view>_instances.json
    <part>__<view>_masks.npz
    truth_masks/T0001.png ...
  results/
    results_index.json
    run_manifest.json
    effective_config.json
    part_summaries.json
    priority_ranking.json
    cross_view_merges.json
    review_list.json
    reference_check.json
    <part>/
      part_summary.json
      cross_view_merges.json
      review_list.json
      reference_check.json
    <part>__<view>/
      instances.json
      instance_masks.npz
      review_entries.json
      reference_check.json
      masks/<instance_id>.png
```

每个视角的 `instances.json` 记录：

- 全局唯一实例编号，格式为 `<part_id>__<view_id>__I0001`。
- `pixels_yx`：该掩码覆盖的像素集合。
- `instance_masks.npz` 中的同名布尔掩码键，以及 `label_map` 合并标签图。
- 面积、边缘分形维数、边缘粗糙度、径向凸瓣数、阴影方向梯度相干度及方向。
- 空蚀类型、置信度、备选类型、边界原因、严重等级。
- 候选来源、NMS 证据、油污/涂层剔除的像素数与剔除策略。
- 仅用于合成基准核对的真值匹配编号和 IoU。

`priority_ranking.json` 每项都带参与实例编号；`cross_view_merges.json` 每个合并组都带成员实例、表面坐标差、面积差和匹配阈值。

## 数据生成

生成器用 `numpy.random.Generator(PCG64(seed))` 固定噪声和中途抽取顺序。每个画面包含：

- 钢板底纹、照明渐变与轧制纹理；
- 独立空蚀坑与彼此紧邻、最终合为一个实例的群聚空蚀区；
- 低对比涂层剥落斑块与细长油污条痕；
- 油污覆盖空蚀坑、剥落斑块与空蚀坑相邻、极小空蚀点三类退化情形；
- 同一部件的多视角共享物理缺陷和每个视角独有的缺陷。

真值逐实例保存掩码、物理编号、类型、生成参数、退化标签和表面中心坐标。`dataset.json` 保存每个视角的相机焦距、主点、拍摄距离和视角平移量。

## 处理流程

1. **背景与候选**：用中值滤波估计钢底色，按两档局部对比度阈值提取候选；闭运算连接群聚区内部窄桥；按 8 邻接连通域生成实例候选。
2. **候选抑制与合并**：按面积和灰度对比抑制贴近底色或过小的候选；按 IoU/包含度执行重叠 NMS，重复候选只保留一个并记录抑制依据；细长候选通过开运算剔除油污条痕，若仍残留大块邻近非空蚀区域，则改用嵌套的高阈值紧凑候选。
3. **形态判定**：
   - 掩码面积；
   - 边界盒计数的分形维数；
   - 周长相对同面积圆的粗糙度；
   - 掩码内部 Sobel 梯度主方向相干度；
   - 径向凸瓣数。

   规则分数组合为 `independent_pit`（独立空蚀坑）、`cluster`（群聚空蚀区）、`spall_confusion`（剥落混淆）。当面积、边缘粗糙度、阴影梯度或分数间隔位于声明的边界带时，置信度封顶并输出 `alternative_type`，不强行给出单一强判定。
4. **等级与优先级**：实例等级同时比较像素面积阈值与画面面积占比阈值，并对群聚类型执行升级规则；部件等级由去重后的空蚀面积占比加上群聚区数量修正后按配置阈值判定。检修排序为严重等级降序、面积占比降序、群聚区数量降序、部件编号升序。
5. **跨视角关联**：使用标定参数和拍摄距离反投影：

   ```text
   surface_xy_mm = camera_offset_mm
                 + (pixel_xy - principal_point_px) * distance_mm / focal_px
   ```

   同一部件不同视角中，表面坐标差不超过阈值且相对面积差不超过阈值的实例合并；代表实例取面积较大者，重复面积不再二次计入部件占比。
6. **复核清单**：列出低置信、接近判定边界、存在备选类型、疑似油污覆盖、疑似相邻涂层剥落干扰的实例，附掩码摘要、特征值、触发原因和待人工填写的调整字段。
7. **独立参考**：`reference_features.py` 不导入分割器，只按真值掩码重新计算边缘分形维数和阴影方向梯度。与分割实例特征逐项比较，超出 `reference_tolerance` 的实例进入类型判别可疑清单，并说明类型标签是否可能由分割误差造成。

## 复核后调整等级

复核清单中的每条记录带 `manual_override`、`final_grade` 和 `review_status`。可用如下 JSON 批量写入现场核对结果：

```json
{
  "runner__view_0__I0001": {
    "grade": "major",
    "type": "independent_pit",
    "note": "现场确认补焊范围扩大",
    "reviewed_by": "检修工程师"
  }
}
```

```bash
python3 run.py \
  --output sample_output \
  --apply-overrides review_overrides.json
```

调整结果持久化到顶层及部件级 `review_list.json`，并生成 `review_overrides_applied.json`。自动分级和优先级汇总仍保留，便于审计自动结果与人工结论的差异。

## 固定种子与并发

- 样本中的实例编号由部件、视角和行优先扫描顺序共同确定，不使用全局可变计数器。
- 每个视角输出独立目录，多个部件或视角并发处理时不会串号。
- JSON 使用键排序和稳定列表排序；内容指纹只覆盖实例掩码哈希、类型、等级、排序、合并组和复核条目。
- 同一固定种子重跑时，实例集合、掩码、类型、等级、排序、合并组与复核条目逐项一致，与线程数无关。

## 验收

```bash
python3 -m unittest discover -s tests -v
python3 run.py --verify-only --output sample_output
```

当前固定样本的验收结果：

- 6 个视角均得到 6 个空蚀实例，与 6 个真值空蚀实例一一匹配；
- 各视角平均匹配 IoU 约 0.81–0.89；
- 36 个分割实例编号全局唯一且与真值掩码逐实例对齐；
- 独立参考实现复算 36 个实例，类型结论不一致数为 0；
- 跨视角共识别 15 个重复合并组，合并证据字段完整；
- 复核清单覆盖低置信/边界、油污覆盖和相邻涂层剥落三类原因。

## 测试与限制

- 测试使用标准库 `unittest`，不额外依赖 pytest、scipy 或深度学习运行时。
- 合成基准用于算法回归和接口验收，不代表真实停机检修图像的最终精度；部署真实数据时应在 `config.json` 中重新标定阈值并保留人工复核。
- 多视角面积占比的分母采用单个观测画面的像素面积，适用于本生成器中高度重叠的部件表面视角。真实多视角拼接时应替换为实际可见表面并集面积。
