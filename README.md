# 天文公众科学前缀训练工作台

本项目用固定整数种子合成志愿者标注的星空观测记录，冻结一个小型 Transformer
基座模型，只训练由观测地点、天区坐标和志愿者分歧度构成的连续前缀，以及输出
适配头。系统会产生可复算的数据切分、逐轮训练审计、留出分歧样本对比表、推荐
结论，并提供误判样本与训练影响候选的查看视图。

## 环境

```bash
python3 -m pip install -r requirements.txt
```

项目依赖 PyTorch 与 NumPy，不访问任何外部模型或服务。默认数据种子为
`20261208`。

## 快速运行

```bash
python3 -m astroprefix.cli run --seed 20261208
```

该命令依次完成：

1. 生成 `720` 条默认观测记录并写入 `data/star_observations.seed-20261208.jsonl`。
2. 建立字符词表与按 `pool × hidden_class` 分层的留出切分清单。
3. 对 `4/8/16` 三种前缀长度和 `5/10/20` 三种训练步数训练九组配置。
4. 在留出集上比较三个易混类别对、分歧样本、一致样本和总体准确率。
5. 输出推荐结论与配置持久化记录。

也可分步执行：

```bash
python3 -m astroprefix.cli prepare --seed 20261208
python3 -m astroprefix.cli train \
  --seed 20261208 \
  --prefix-lengths 4,8,16 \
  --steps 5,10,20
```

## 输出

- `data/star_observations.seed-20261208.jsonl`：生成器样本。
- `data/dataset_manifest.seed-20261208.json`：记录数量、类别/池计数、数据集哈希。
- `data/split.seed-20261208.json`：可复算的切分清单，含训练/验证照片标识、
  分层计数、易混类别对留出分歧样本计数和 `split_id`。
- `data/vocab.seed-20261208.json`：固定字符词表与指纹。
- `results/base_models/`：冻结基座检查点与参数指纹。
- `results/configs/<config-id>/`：每个配置的最终检查点、逐轮前缀/适配头状态、
  训练审计、留出预测、指标和版本历史。
- `results/comparison.json`、`comparison.csv`、`comparison.md`：对比表。
- `results/recommendation.json`：按配置生成的可复算推荐结论。

配置标识形如 `seed-20261208-p8-s60`，显式包含种子、前缀长度和训练步数。

## 方法

生成器为每个天区同时构造易混类别对。星系/球状星团、星系/行星状星云、
球状星团/行星状星云三类配对共享天区中心，并包含一对分歧标注。切分时优先
选择整组留出，确保每个易混类别对在验证集中至少有一组分歧样本。

前缀编码器把以下连续特征映射为 `prefix_length × hidden_size` 的软前缀：

- 观测站点 one-hot；
- 赤经、赤纬的一阶与二阶三角函数特征；
- 分歧度、票型熵、最高票占比、是否分歧，以及类别票型比例。

基座是两层、宽度 64 的微型 Transformer。它的 token embedding、位置嵌入、
注意力与前馈层在训练前全部设置 `requires_grad=False`。优化器只接收前缀编码器
与输出适配头参数。训练前、每一步和训练后都会逐元素比较基座快照与参数指纹；
前缀或适配头没有更新、基座发生变化都会写入 `anomalies`。

每个训练步的前缀锚点向量与完整适配头权重保存在 `rounds.pt`；可按
`rounds.jsonl` 查看前缀/适配头参数范数、更新增量、损失和异常代码。

## 推荐规则

基线取最小前缀长度与最少训练步数的组合。候选配置必须同时满足：

- 留出分歧样本准确率相对基线有正增益；
- 留出一致样本准确率没有超过容忍阈值的退化；
- 不存在明确负向的易混类别对。

在符合条件的候选中，按有证据的正向类别对数量、最差类别对准确率、分歧样本
准确率、一致样本准确率依次比较。总体准确率只展示，不用于单独决定推荐。
若某个类别对的增益区间跨越正负阈值或未达到稳定判定门槛，推荐结论会把它列为
`status: "uncertain"`。

## 误判查看

```bash
python3 -m astroprefix.cli inspect \
  --config-id seed-20261208-p4-s5 \
  --pool disagreement \
  --limit 20
```

完整视图写入 `results/inspections/<config-id>.json`，包括：

- 每张误判照片的实际类别、预测类别、完整预测概率分布；
- 前缀向量形状、范数、均值和前三个 token 的编码预览；
- 同一天区混淆方向汇总，例如 `planetary_nebula->galaxy`；
- 训练集中涉及实际/预测类别的分歧标注候选，按同天区、同易混类别对、
  前缀余弦相似度和坐标距离排序；
- 候选样本的志愿者票型与分歧度，供人工回溯。

影响候选是标注级审查线索，不宣称是梯度级因果归因。

## 复现与版本

同一配置首次训练后，重复执行 `train` 会直接复用既有记录。对比表、CSV、
Markdown 与推荐 JSON 不包含时间戳，固定种子和同一输入签名的重跑结果逐字段
一致。

输入签名覆盖数据集哈希、切分 ID、词表指纹、基座参数指纹、代码指纹和训练
超参数。若同一配置的输入签名改变，或使用 `--force` 重训，旧记录会复制到
`results/configs/<config-id>/history/`，并在 `version_history.jsonl` 写入
`version_change` / `superseded` 事件。`status` 命令可查看当前版本、签名和
历史覆盖次数：

```bash
python3 -m astroprefix.cli status --seed 20261208
```

## 验证

```bash
python3 -m unittest discover -s tests -v
```

