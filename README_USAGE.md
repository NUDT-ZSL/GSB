# 盲文三领域 LoRA 集成蒸馏与分块 int8 量化工具

仅依赖 Python 3.10+ 标准库与 NumPy 的完全离线工具链。把现行盲文（`current`）、
双拼缩略盲文（`pinyin`）、数理化记法（`science`）三个 LoRA 适配器蒸馏为一个
领域条件化的低秩学生模型，再做分块 8 位对称量化，并按配置阈值输出裁决单。
所有样本、适配器与基座均由固定种子和确定性规则构造，不联网、不下载权重。

## 目录结构

```
config/run_config.json        学生结构、量化块、温度、路由权重、损失阈值
adapters/lora-<domain>.json   三份确定性 LoRA 适配器（秩、alpha、目标模块、A/B）
samples/<split>_<domain>.json 固定规则生成的训练与三领域验证样本
runs/<run-id>/                每次运行的全部持久化记录
braille_distill/              纯 NumPy 实现
main.py                       CLI 入口
```

## 命令

```bash
python3 main.py setup --workspace .
python3 main.py run --workspace . --run-id <run-id>
python3 main.py read --workspace . --run-id <run-id>
python3 main.py acceptance --workspace .
```

`read` 在缺少运行标识（`BD-102`）、标识不存在（`BD-101`）或记录不完整
（`BD-103`）时以非零退出码拒绝读取。

## 关键设计

- **确定性规则与词表**：`vocab.py` 定义共享词表与三套局部、可从历史窗口判定的
  转写规则；数字指示符 `NUM`、缩略 `CTR`、分段 `SEG_S/SEG_E/FRA`、边界吸收 `NB`
  均为领域特定标记，天然体现合并时的跨领域干扰。
- **LoRA 适配器库**：`adapters.py` 以规则硬标签构造目标 logit，用截断 SVD 把所需
  权重增量拟合成 LoRA 因子；有效秩按矩阵维度自动钳制并逐模块写入。
- **教师集成与温度**：`teachers.py` 对同一批样本分别前向三教师，按领域路由权重
  混合温度软化分布，同时保留硬标签；`entropy_check.json` 记录升温时熵单调不减。
- **低秩学生**：`student.py` 手写前向/反向与 Adam，含输入投影、输出投影与一条绕过
  tanh 瓶颈的输入→logits 直连低秩路径，并拼接领域嵌入实现单模型多领域；损失为软、
  硬交叉熵加权和，训练日志逐轮分别给出软/硬分量。
- **分块 int8 量化**：`quantize.py` 按配置块大小与轴（`flat`/`row`）做对称量化，
  立即反量化并逐块给相对 L2 误差、全局最大误差；全零块与越界块按退化策略标注。
  推理路径使用反量化浮点权重，结果可复现。
- **损失归因**：`evaluate.py` 在同一验证集上分别统计三领域下一词令牌、分段符号、
  词边界准确率，并拆分相对教师的总损失、蒸馏集成单独损失、量化单独损失。
- **裁决**：`verdict.py` 逐项比对每领域阈值与最小压缩比，给出触发阈值名、理由与
  不通过时的块大小/温度调整建议，不自动重训。

## 运行记录（runs/&lt;run-id&gt;）

`manifest.json`、`config_snapshot.json`、`baseline.json`、`training_log.json`、
`entropy_check.json`、`quantization_errors.json`、`accuracy_comparison.json`、
`size_and_inference.json`、`verdict.json`、`student_state.json`。
任一文件缺失或 manifest 未标记完整，`read` 一律以 `BD-103` 拒绝。

## 验收

`acceptance` 子命令执行九项检查：适配器基线、熵单调性、固定种子损失序列复现、
量化误差表、损失归因、压缩比与同进程重复推理计时、阈值翻转一致性、业务错误码、
裁决可重算。默认阈值档为 `ACCEPT`，严格档（零损失容忍、不可达压缩比）为 `REJECT`，
用以验证裁决随阈值一致变化。
