# 使用指南

## 环境准备

```bash
python3 -m pip install "numpy>=1.24" "Pillow>=10"
```

## 一键演示

```bash
./run_demo.sh
```

## 分步执行

1. 生成固定种子的合成首帧与行为文本样本：

   ```bash
   python3 scripts/generate_sample_data.py --seed 42 --out sample_data
   ```

2. 执行生成（帧序列、指标报告、日志写入 `output/`）：

   ```bash
   python3 run_pipeline.py generate \
       --image sample_data/first_frame_seed42.png \
       --text "猫从坐姿起身向画面右侧行走并转头，持续12帧" \
       --seed 42 --frames 12 --out output
   ```

3. 修改帧数后再次执行，仅重算受影响的尾部时间段：

   ```bash
   python3 run_pipeline.py generate \
       --image sample_data/first_frame_seed42.png \
       --text "猫从坐姿起身向画面右侧行走并转头，持续12帧" \
       --seed 42 --frames 16 --out output
   ```

4. 从日志重放并逐帧校验：

   ```bash
   python3 run_pipeline.py replay --log output/generation_log.json
   ```

## 输出产物

- `output/frames/frame_XXXX.png`：连续帧序列。
- `output/metrics_report.json`：光流平滑度、轨迹连续性、外观保持、条件一致性。
- `output/generation_log.json`：输入参数、条件潜变量摘要、逐帧运动状态、指标与校验和。
- `output/incremental_state.json`：增量重算所需的签名、状态与像素校验和。

## 运行测试

```bash
python3 -m unittest tests.test_pipeline -v
```
