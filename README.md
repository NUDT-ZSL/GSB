# 低资源语言统计翻译基线（离线、确定性、纯标准库）

面向田野语言学场景的短语统计机器翻译（SMT）基线：从数百条平行句对与词对齐
诱导带概率的短语翻译表，从目标单语语料训练加一平滑 n-gram 语言模型，对测试句
做全短语切分与单调柱搜索解码，输出可人工比对的译文、分数分解、短语对齐依据与
未登录短语清单。全程仅使用 Python 3 标准库，无网络、无第三方依赖、无随机源，
同一输入重复运行结果字节级一致。

## 目录结构

```
smt/
  errors.py       业务错误码（E1xxx–E5xxx）、错误记录与收集器
  corpus.py       平行句对 / 词对齐 / 单语语料 / 测试句读取与校验
  phrasetable.py  对齐一致性短语抽取、翻译概率聚合、增量更新
  langmodel.py    加一平滑 n-gram 语言模型、OOV 处理、困惑度
  segment.py      全短语切分枚举与词级/字符级未登录回退
  decoder.py      单调柱搜索解码器 + 独立穷举参考解码器
  snapshot.py     快照持久化、语料指纹与过期校验
  cli.py          train / update / decode / crosscheck / pipeline 命令行
data/             人工构造的平行句对、词对齐、单语语料、测试句
tests/            40 个 unittest 用例
snapshots/ out/   快照与解码报告输出目录
run_example.sh    一键完整演示
```

## 数据格式

- 平行句对 `data/parallel.zh-en.txt`：每行 `源句 ||| 目标句`，空白分词，`#` 开头为注释。
- 词对齐 `data/alignments.zh-en.txt`：每行 `句编号 ||| i-j ...`，位置从 0 开始，
  句编号与平行句对的有效行序号（从 1 开始）对应。
- 单语语料 `data/mono.en.txt`：每行一个目标句。
- 测试句 `data/test.zh.txt`：每行一个源句，空行会被保留并在解码时报告失败原因。

## 命令行示例

```bash
# 1) 短语表诱导 + 三元语言模型训练，写入快照
python3 -m smt.cli train \
  --parallel data/parallel.zh-en.txt \
  --alignment data/alignments.zh-en.txt \
  --mono data/mono.en.txt \
  --snapshot snapshots/snapshot.v1.json \
  --order 3

# 2) 柱搜索解码（柱宽 5、输出前 3、固定种子标注 42）
python3 -m smt.cli decode \
  --parallel data/parallel.zh-en.txt \
  --alignment data/alignments.zh-en.txt \
  --mono data/mono.en.txt \
  --snapshot snapshots/snapshot.v1.json \
  --test data/test.zh.txt \
  --output out/decode.v1.json \
  --beam-size 5 --nbest 3 --seed 42

# 3) 与独立穷举参考解码器交叉比对 n-best
python3 -m smt.cli crosscheck \
  --parallel data/parallel.zh-en.txt \
  --alignment data/alignments.zh-en.txt \
  --mono data/mono.en.txt \
  --snapshot snapshots/snapshot.v1.json \
  --test data/test.zh.txt \
  --output out/crosscheck.json --beam-size 5 --nbest 3

# 4) 语料增补后的增量更新（版本号 +1，记录受影响短语与 n-gram）
python3 -m smt.cli update \
  --parallel data/parallel.zh-en.txt \
  --alignment data/alignments.zh-en.txt \
  --mono data/mono.en.txt \
  --snapshot snapshots/snapshot.v1.json

# 一键跑完整流程（含快照过期与确定性核验）
./run_example.sh
```

退出码：`0` 全部成功；`1` 部分成功（存在失败句或可恢复告警导致的非零统计）；
`2` 致命错误（快照损坏/过期、文件缺失等）。

## 关键设计

### 短语表诱导

- 对齐一致性：源区间内对齐到的每个目标词，其对齐源词必须全部落在该区间内，
  跨对齐边的碎片被排除；两端未对齐目标词按一致性原则吸收并枚举扩展。
- 句级跳过并给出可见原因：句长悬殊 `E1002`、对齐稀疏 `E1003`、缺对齐 `E1006`、
  抽不出短语 `E1009`。
- 同一源短语的多个目标译文按最大似然估计
  `p(t|s) = count(s,t) / Σ_t' count(s,t')`，概率归一。
- 每条记录保留源短语、目标短语、概率、计数、来源句编号与对齐边；重复短语对
  `E1008` 聚合去重并保留信息级提示。

### 语言模型与 OOV

- 阶数可配置（`--order`，默认 3），每句包裹 `<s>` / `</s>`。
- 加一（Laplace）平滑；未见历史逐级回退到更短 n-gram，任意序列都有有限分数。
- 词表外词统一映射为 `<unk>`，`<unk>` 属于词表，因此 OOV 候选获得稳定有限的
  惩罚概率而不会被丢弃；解码时再叠加可配置的 `--oov-penalty`（默认 -10）。
- 报告训练语料困惑度，快照内记录 OOV 处理规则。

### 切分与回退

- 动态规划枚举所有完整切分，超过 `max_segmentations` 截断并记录 `E3001`，
  始终保留完整路径；另有贪心保底切分保证每句至少一条完整结果或明确失败原因。
- 未登录片段两级回退：词级透传（优先）与字符级拆分，均写入未登录短语清单。

### 柱搜索解码

- 状态含已覆盖源位置（单调边界）、目标词序列与 TM/LM/OOV/惩罚各累计分量。
- 总分
  `w_tm·TM + w_lm·LM + OOV − phrase_penalty·短语数 − word_penalty·目标词数`，
  权重与惩罚均可通过命令行配置。
- 每个覆盖位置保留 `--beam-size` 个假设；最终补 `</s>` 的 LM 分后按总分统一
  排序，输出前 `--nbest`，同分按“表命中 > 词级回退 > 字符级回退 > 译文”破并。
- 参考解码器独立穷举全部切分 × 译文组合，验收时与柱搜索 n-best 确定性比对。

### 快照与版本

- 单个确定性 JSON 快照：schema/table/lm 三个版本号、三份输入语料的 SHA-256
  指纹、短语表聚合记录与每句原始抽取缓存、语言模型全部计数与词表。
- 解码前重算指纹，任一不一致即判过期并拒绝解码（`E4002`，退出码 2）。
- `update` 只重算受影响句的原始短语与全部 n-gram 聚合计数，版本号 +1，并在
  快照中记录受影响源短语与 n-gram 数量。

## 错误码

| 码 | 含义 | 严重级 | 处理策略 |
| --- | --- | --- | --- |
| E1000 | 文件不存在/不可读 | error | 终止对应阶段 |
| E1001 | 平行句对格式异常 | warning | 跳过坏行 |
| E1002 | 句长悬殊 | warning | 跳过该句抽取 |
| E1003 | 对齐稀疏 | warning | 跳过该句抽取 |
| E1004 | 对齐项格式异常 | warning | 剔除坏项 |
| E1005 | 对齐越界 | warning | 剔除越界点 |
| E1006 | 对齐编号缺失/重复/越号 | warning | 跳过相关句 |
| E1007 | 空句 | warning | 解码时记为失败句 |
| E1008 | 重复短语对 | info | 聚合计数去重 |
| E1009 | 抽不出一致短语 | warning | 跳过该句 |
| E2001 | 单语空行 | warning | 跳过该行 |
| E2002 | LM 阶数非法 | error | 拒绝加载 |
| E3001 | 切分数超上限 | warning | 截断并保留完整路径 |
| E3002 | 无法完整切分 | error | 该句失败 |
| E4001 | 快照损坏 | error | 拒绝加载 |
| E4002 | 快照过期 | error | 拒绝解码 |
| E5001 | 单句解码失败 | error/warning | 记录原因并继续后续句 |

## 输出报告

解码 JSON 报告包含：快照版本、解码参数、成功/部分成功/失败句统计、困惑度、
错误清单，以及每句的合法性检查、短语覆盖率、未登录短语清单和候选列表。
每个候选含完整译文、总分与 TM/LM/OOV/短语惩罚/词惩罚分量、短语切分序列、
源目标位置对照与短语表证据（来源句、对齐边、表概率）。

## 测试

```bash
python3 -m unittest discover -s tests -v
```

覆盖：对齐一致性与跨边排除、概率归一与一词多译、句级跳过原因、加一平滑与
OOV 稳定惩罚、全切分与两级回退、n-best 分数单调性、柱搜索与穷举参考一致性、
快照往返/过期拒绝/版本递增、输入异常容错与退出码。
