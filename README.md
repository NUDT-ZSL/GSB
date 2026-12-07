# 摄影档案库副本采样评估与加盐重分区

本项目用 Python 3 标准库实现一套本地可重复执行的副本归档均衡流程：固定种子合成带
倾斜分布的照片副本记录，解析并统计目录负载，采样预估倾斜，对过载目录做加盐子分区
拆分，再把新子分区按最小负载差补到空闲节点，最后完成唯一归属、迁移、守恒核对与持久化。

全程不依赖第三方包、网络或外部数据集。

## 目录结构

- `photo_repartition/`：实现代码
  - `parser.py` 元数据解析与按行号拒绝清单（要求 1）
  - `stats.py` 目录/节点统计与字节、条数双维度倾斜度（要求 2）
  - `sampling.py` 固定种子采样、误差与低置信覆盖（要求 3）
  - `subpartition.py` 过载识别与加盐子分区拆分（要求 4）
  - `assignment.py` 保留原归属 + 最小负载差节点分配（要求 5）
  - `verification.py` 唯一归属、迁移清单与守恒核对（要求 5、6）
  - `persistence.py` 确定性 JSON 持久化与查询（要求 7）
  - `report.py` 均衡度对比 Markdown 报告（要求 8）
  - `synthesize.py` 固定种子样本与初始节点映射合成
  - `pipeline.py`、`cli.py` 端到端编排与命令行入口
- `tests/`：仅使用标准库 `unittest` 的测试
- `data/`：运行后生成的样本数据（已被 git 忽略）
- `store/`：运行后生成的持久化结果与报告（已被 git 忽略）

## 元数据格式

每行一条副本记录，字段用 `|` 分隔，顺序为：

```
文件路径|副本尺寸字节数|拍摄日期|目录标签
```

空行、字段数不为 4、任一字段为空、尺寸非正整数都会按行号进入拒绝清单，不中断解析。

## 快速开始

一键执行“生成样本 -> 全流程 -> 复现核对 -> 打印报告”：

```bash
./run_all.sh
```

也可以分步执行：

```bash
python3 -m photo_repartition generate
python3 -m photo_repartition run
python3 -m photo_repartition verify
python3 -m photo_repartition report
```

### 查询能力

```bash
# 按副本标识查询当前节点与所属子分区
python3 -m photo_repartition query-replica 0001ca5987a54f48

# 按节点查询承载的副本清单
python3 -m photo_repartition query-node node-00
```

### 可调参数

`run` 子命令支持固定种子、采样比例、低置信样本下限与过载阈值：

```bash
python3 -m photo_repartition run \
  --seed 20261208 --sample-rate 0.10 --min-sample 30 --skew-threshold 1.5
```

## 关键设计

- **可复现**：合成与采样都使用固定种子；副本标识由文件路径的 SHA-256 前缀确定；
  子分区桶号由 `盐|目录|副本标识` 的 SHA-256 取模确定；JSON 以排序键写入。
- **采样预估**：按固定比例不放回抽样，目录估算字节 = 样本字节 / 采样比例；输出逐目录
  相对误差、全局误差上限与 RMSE；样本量低于下限时标记低置信，并在拆分决策中改用全量精确值。
- **加盐拆分**：仅对达到倾斜阈值的目录拆分，子分区数量按相对平均负载的倍数确定并限制
  在 1 到 8 之间，保证同目录副本不重不漏、字节守恒。
- **节点分配**：未拆分目录保持原节点；新子分区按字节从大到小、以 LPT 贪心依次放到当前
  负载最小的节点，分配过程实时累计负载，保证结果确定。
- **守恒核对**：检查每个副本恰好出现一次、拆分不重不漏、重分区前后总字节一致，并生成
  迁移副本与未迁移副本清单。

## 持久化结果

`store/` 下写入 20 个确定性文件，核心包括：

- `replica_assignments.json`：每个副本的初始节点、当前节点、子分区与目录
- `node_inventory.json`：每个节点承载的副本标识清单
- `split_plan.json`、`node_by_subpartition.json`、`assignment_steps.json`
- `skew_evaluation.json`、`sampling_estimation.json`、`low_confidence_overrides.json`
- `initial_node_stats.json`、`final_node_stats.json`、`balance_comparison.json`
- `uniqueness_check.json`、`change_set.json`、`split_conservation.json`、`byte_conservation.json`
- `report.md`：扩容审批引用的完整对比报告

`verify` 会重新运行同一输入并比对所有持久化文件的 SHA-256，确认逐条字节级一致。

## 测试与验收

```bash
python3 -m unittest discover -s tests -v
```

测试覆盖解析拒绝规则与不可变性、双维度倾斜主导维度、加盐拆分确定性与不重不漏、端到端
统计核对、唯一归属、字节守恒、均衡度严格下降、持久化查询与重复执行一致性。

默认固定种子下的一次参考结果：

- 接受 6680 条、拒绝 7 条
- 节点字节最大/平均比由 2.3278 降到 1.1710
- 分区级最大/平均比由 4.2945 降到 1.9448
- 唯一归属、拆分守恒、总字节守恒与重复执行一致性全部通过
