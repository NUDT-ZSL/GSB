# 朗读节奏时序偏差审计（离线）

仅依赖 NumPy，在本机离线完成单声道练习录音的节奏时序偏差审计：有效发音段/静音段切分、
逐音节参考偏移、句内停顿漏停/多停、词项抢读/拖读、讲评参考区间，并按学生与练习批次持久化、
支持同配置重跑的逐字段一致性重放。

## 目录结构

- `rhythm_audit/`：审计包
  - `wavio.py`：16-bit PCM / 32-bit float 单声道 WAV 读写
  - `vad.py`：分帧短时能量 + 谱平坦度，滑动历史分位数本底估计、双门限滞后回退、气口合并
  - `syllable.py`：能量谷 + 谱变化音节切分，样本级包络细化与全局保序对齐、参考偏移判定
  - `pause.py`：停顿容差窗口内最优匹配，漏停/多停/过长/过短分类与生效区间
  - `words.py`：抢读（持续提前且压缩）/拖读（边界后移且拉长）词项与边界证据
  - `grading.py`：逐句讲评参考区间，偏差条目可回溯；合格句产生空偏差结论
  - `persistence.py`：规范化 JSON、输入指纹、批次索引与重放逐字段比对
  - `pipeline.py` / `cli.py`：主流水线与命令行入口
- `scripts/generate_samples.py`：本地合成录音、题目标注与注入真值
- `data/config/tolerance.json`：参考语速范围与全部容差配置
- `data/samples/`、`data/annotations/`、`data/ground_truth/`：本地生成的样本与真值
- `tests/`：验收测试与 VAD/校验单元测试

## 快速开始

```bash
pip install -r requirements.txt

# 1. 生成本地合成样本（含抢读、拖读、漏停、多停及合格样本）
python3 scripts/generate_samples.py

# 2. 对一条录音执行审计并按学生/批次持久化
python3 -m rhythm_audit analyze \
  --wav data/samples/comprehensive.wav \
  --annotation data/annotations/rhythm_drill_001.json \
  --config data/config/tolerance.json \
  --student stu01 --batch batch20261208 \
  --recording-id comprehensive --run-id comprehensive_v1 \
  --store data/store

# 3. 同录音同容差重跑后，逐字段重放比对（identical=true 表示两次讲评无差异）
python3 -m rhythm_audit replay --store data/store \
  --student stu01 --batch batch20261208 \
  --previous-run comprehensive_v1 --current-run comprehensive_v2

# 4. 运行验收测试
python3 -m unittest discover -s tests -v
```

## 样本场景与真值

| 场景 | 注入真值 | 期望讲评区间 |
| --- | --- | --- |
| `qualified` | 无注入 | `within_tolerance`，空偏差结论 |
| `rush_only` | 词项抢读（音节提前且词内压缩） | `minor_deviation` |
| `long_pause_only` | 单个停顿过长 | `minor_deviation` |
| `comprehensive` | 抢读 + 漏停 + 多停 + 拖读 | `major_deviation` |

注入标注写入 `data/ground_truth/<scenario>.json`，作为判定真值参与 `tests/` 中的逐项对照。

## 确定性说明

- 合成样本使用固定随机种子；算法仅使用 NumPy，无在线依赖、无随机分支。
- 持久化采用键排序、固定分隔符的规范化 JSON，并对录音/标注/配置记录 SHA-256 指纹。
- 重放比对剥离 `run_id`、`created_at` 后逐字段比较，差异条目带 JSON 路径定位。
