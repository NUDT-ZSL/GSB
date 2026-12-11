# 记录格式

## 台账

`ledger.txt` 每条记录一行，字段顺序固定，分隔符支持空格、制表符、逗号、分号和
竖线。带表头的 CSV 也可读取。字段依次为：

| 序号 | 字段 | 类型 | 含义 |
|---:|---|---|---|
| 1 | `fish_id` | 字符串 | 鱼只标识；同一标识可跨池、跨时段出现 |
| 2 | `pool_id` | 字符串 | 培育池标识，例如 `P01` |
| 3 | `slot_id` | 字符串 | 观测时段，例如 `T01` |
| 4 | `segment_no` | 整数 | 轨迹段序号，从 1 开始 |
| 5 | `duration_ms` | 整数 | 轨迹持续时长，千分之一秒 |
| 6 | `displacement` | 整数 | 位移量量化值 |
| 7 | `speed` | 数值 | 平均速度量化值 |
| 8 | `activity` | 整数 | 活动标签码；非零视为活动 |
| 9 | `valid_mask` | 0/1 | 逐轨迹有效观测掩码 |
| 10 | `tail_padding` | 整数 | 尾部补齐长度；非零视为补齐位置 |
| 11 | `completeness` | 0/1/NA/其他 | 记录完整性标记 |

`completeness` 为 `1` 或 `C`/`complete` 时有效；为空、`NA`、`null`、`-` 或
`0` 时为缺失；其他非有效取值视为自相矛盾。`#` 开头的行和首个表头行会被跳过。

## 维度清单

`dimensions.csv` 列出完整池时段网格：

```text
pool_id,slot_id
P01,T01
...
```

维度清单用于识别整段缺测时段。没有记录但存在于清单中的池时段会以
`INADMISSIBLE / RECOLLECT` 明确输出，而不是消失。

## 独立事实

`facts.csv` 由独立复核流程生成，至少包含：

```text
pool_id,slot_id,total_fish,active_fish
```

也接受 `proportion`、`ratio` 与 `inadmissible` 列。事实文件只用于校验和
选择裁定依据，不会被内核改写。

## 生成档

```bash
python3 tools/generate_dataset.py --out work/base --profile base --seed 1356
python3 tools/generate_dataset.py --out work/scale --profile scale --seed 1356
python3 tools/generate_dataset.py --out work/nodrift --profile nodrift --seed 1356
python3 tools/generate_dataset.py --out work/drift-suite/seed-001 \
  --profile drift-suite --seed 1
```

基准档每池时段约有 590–700 条鱼、每鱼 12 个轨迹段；三倍档每鱼 36 个轨迹段；
漂移档每鱼 4 个轨迹段。生成器同时产生跨池同名鱼只、跨段重复鱼只、单轨迹鱼只、
全程零活动鱼只、低活动占比鱼只、重复行、补齐行、完整性异常行、乱序到达和
整段缺测时段。
