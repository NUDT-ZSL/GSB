# 本地清唱后期编辑工作台

面向录音棚本地工作站的单声道清唱校正工具。项目使用 NumPy 完成逐帧基频估计、音符切分、相位连续移调、共振峰包络补偿和基音同步重叠相加伸缩；使用 Flask 提供本机 HTTP 接口；使用 Python 标准库 `sqlite3` 持久化音符参数、缓存片段和增量状态。

## 环境准备

Linux / WSL Ubuntu 下执行：

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

建议使用 Python 3.11 或更高版本。

## 一键生成与处理

```bash
python sample_generator.py --output-dir data/demo
python run_workbench.py process
```

也可以一次完成固定种子样本生成和首轮全量处理：

```bash
python run_workbench.py all
```

默认产物：

- `data/demo/vocal.wav`：16 bit、单声道、22050 Hz 清唱 PCM。
- `data/demo/annotations.json`：逐音素区间、参考音高、目标音阶、逐音符目标时长、基频真值和注入事件。
- `data/workbench.sqlite3`：音符参数、依赖闭包、片段缓存、全量 PCM 和重算记录。
- `artifacts/report.json`：完整基频轨迹、切分、校正、伸缩、验收和增量比对报告。
- `artifacts/corrected.wav`：移调校正后的 PCM。
- `artifacts/stretched.wav`：按节拍网格和目标时长伸缩后的 PCM。
- `artifacts/result.json`、`artifacts/analysis.json`、`artifacts/notes.json`：便于脚本读取的摘要。
- `artifacts/incremental_corrected.wav`、`artifacts/incremental_stretched.wav`：最近一次增量重算片段。

固定种子样本包含一个弱基频/强二次谐波的八度候选段、一个滑音音符、一个强颤音音符，以及每个元音后的呼吸间隙和开头静音，用于验证八度纠正、边界切分与伸缩上界。

## 启动 HTTP 服务

```bash
python server.py
```

默认仅监听回环地址 `127.0.0.1:5000`。可通过环境变量调整路径：

```bash
VOCAL_WORKBENCH_SAMPLE_DIR=/path/to/sample \
VOCAL_WORKBENCH_DB=/path/to/workbench.sqlite3 \
VOCAL_WORKBENCH_OUTPUT=/path/to/artifacts \
python server.py
```

## Flask 接口

### 查询音符

```bash
curl http://127.0.0.1:5000/api/notes
```

返回每个音符的起止采样点、代表基频、目标音阶音高、偏差半音数、校正比率、音高/伸缩残差及实际伸缩比率。

### 修改单音符并增量重算

```bash
curl -X POST http://127.0.0.1:5000/api/notes/N01/correction \
  -H 'Content-Type: application/json' \
  -d '{"correction_ratio": 1.031}'
```

支持参数：

- `correction_ratio`：音符级移调比率，范围 `[0.5, 2.0]`，即正负十二个半音；也可使用别名 `pitch_ratio`。
- `correction_semitones`：以半音数指定移调量，范围 `[-12, 12]`。
- `target_f0_hz`：覆盖该音符目标基频。
- `target_duration_seconds`：覆盖目标时长。
- `stretch_ratio`：直接指定目标时长比率。
- `pitch_tolerance_semitones`：该音符音高容差。
- `correction_enabled`：是否启用校正。
- `reset_correction`：恢复参考音阶目标和自动校正比率。

参数修改后只重算依赖闭包内的片段；未受影响片段从 SQLite 缓存复用。接口响应中的 `incremental.corrected_comparison` 和 `incremental.stretched_comparison` 给出局部结果与全量重算的逐采样比对。若存在分歧，`first_divergence_sample` 和 `first_divergence_note_id` 会定位首个分歧采样点及所属音符。

### 批量修改

```bash
curl -X POST http://127.0.0.1:5000/api/notes/batch-correction \
  -H 'Content-Type: application/json' \
  -d '{"updates":[
        {"note_id":"N01","correction_ratio":1.031},
        {"note_id":"N02","target_duration_seconds":0.9}
      ]}'
```

### 诊断视图

```bash
curl http://127.0.0.1:5000/api/notes/N01/diagnostics
curl http://127.0.0.1:5000/api/diagnostics
```

### 触发重算与读取报告

```bash
curl -X POST http://127.0.0.1:5000/api/recompute \
  -H 'Content-Type: application/json' \
  -d '{"note_ids":["N01"]}'

curl http://127.0.0.1:5000/api/report
```

业务错误统一返回整数错误码和描述，例如：

```json
{
  "ok": false,
  "code": 40006,
  "error_code": 40006,
  "error": "40006",
  "message": "correction_ratio must be in [0.50000000, 2.00000000]",
  "description": "correction_ratio must be in [0.50000000, 2.00000000]"
}
```

非法参数、未知音符和互斥参数会在持久化写入前被拒绝，不会改变音符状态或增量缓存。

## 命令行修改音符

```bash
python run_workbench.py update N01 --ratio 1.031
python run_workbench.py update N02 --duration 0.9
python run_workbench.py update N01 --reset
```

## 算法要点

- 基频：归一化自相关与倒谱候选联合估计，保留强八度候选后按相邻帧中值连续性纠正，再做五点滑动中值平滑。
- 切分：基频跃变、浊音度下降和能量下凹联合判定边界；元音区间约束保证音符不进入静音，且覆盖全部保留的浊音帧。
- 移调：STFT 相位声码器连续相位合成，使用倒谱平滑谱包络补偿共振峰偏移；无需校正的音符逐采样原样通过。
- 伸缩：元音段使用基音同步重叠相加，辅音和静音保持 1.0 比率，所有可拉伸音符受配置上界约束。
- 增量：SQLite 保存音符级校正/伸缩片段、依赖闭包和全量 PCM；局部结果复用未受影响片段，并与全量重算逐采样比较。
- 音质与一致性指标：逐帧音高残差、F1-F3 共振峰偏移、相位连续性、增益变化、实际伸缩比率和首个分歧采样点。

## 测试

```bash
python -m unittest -v
```

测试使用临时目录，覆盖：

- 固定种子首轮处理的基频真值、切分、共振峰、相位、伸缩上界和未校正音符原样通过。
- 单音符修改后局部重算与全量重算逐采样一致。
- 篡改缓存片段后正确定位首个分歧采样点及其所属音符。
- 非法参数与不存在音符不写入持久化状态。
- Flask 查询、诊断、修改与业务错误响应。
