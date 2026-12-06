# 数学解答复核工具 使用说明

## 环境准备

```bash
python3 -m pip install -r requirements.txt   # 仅依赖 NumPy
```

## 命令一览（均为本机离线运行）

```bash
# 1. 初始化规则表（公式语法规则 + 步骤类型规则，可用自定义 JSON 覆盖）
python3 -m solution_reviewer init-rules --dir rules

# 2. 生成确定性样本与标注真值（固定种子；--inject 注入退化样本）
python3 -m solution_reviewer generate --seed 42 --count 14 --out samples \
    --inject illegal_op:0 --inject missing_prerequisite:2 --inject missing_ref:4

# 3. 审阅样本：切分/句法分析/事件抽取/冲突判定/批注，并持久化一轮记录
python3 -m solution_reviewer review --samples samples --store data/store

# 4. 同一解答修改后再次 review，然后对照最近两轮记录
python3 -m solution_reviewer diff --store data/store --solution S0042-01

# 5. 验收：按生成器内嵌真值逐条核对步骤事件、冲突类别与复核清单
python3 -m solution_reviewer verify --samples samples

# 6. 单元/验收测试
python3 -m unittest discover -s tests -v
```

## 退化样本注入类型（--inject kind:样本序号，序号 0 基）

- `illegal_op`：等式两边未同步变形（运算非法，规则 OP-SYNC）
- `missing_prerequisite`：跳过必需前置变形（如未合并同类项直接系数化为 1）
- `missing_ref`：引用不存在的前步序号
- `unknown_symbol`：引用此前从未出现的公式符号
- `ambiguous_bracket`：同层括号缺少配对（复核清单）
- `ambiguous_exponent`：符号项既可按指数也可按下标解释（复核清单）
- `no_verb`：步骤叙述缺少明确的运算动词（复核清单）

## 输出物

- 每份样本：`<id>.problem.txt`、`<id>.solution.txt`、`<id>.truth.json`（标注真值）
- 每轮审阅：`data/store/<id>/round_NNN.json`，含切分结果、公式结构树与符号项清单、
  句法分析（词形/词性/头词/依存标签）、步骤事件、冲突记录、批注解析稿、复核清单
- 批注解析稿中未违规步骤原文逐字符不变，违规步骤在其原文偏移处插入
  `⟦批注|步骤N|类别|原因⟧`；复核清单条目通过步骤序号与公式节点标识与批注对应
