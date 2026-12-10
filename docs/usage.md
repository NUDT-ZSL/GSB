# 使用指南

## 构建与验收

```bash
./scripts/run_acceptance.sh
```

该脚本完成：

1. CMake 配置和 Release 构建；
2. 运行 `energy_tests`、`energy_gtest`（若找到 GTest）和 CTest；
3. 用种子 `20261211` 生成 `artifacts/corpus/standard/`；
4. 运行六档全量分析并写出 `artifacts/runs/energy-report.json`；
5. 运行 `tools/verify_acceptance.py`，写出 `artifacts/runs/acceptance-report.json`。

也可以分步执行：

```bash
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release -DCMAKE_CXX_COMPILER=/usr/bin/g++ \
  -DCMAKE_PREFIX_PATH="$HOME/.local/gtest-1.17"
cmake --build build -j"$(nproc)"
ctest --test-dir build --output-on-failure

./build/energy_ledger generate-corpus --out /tmp/energy-corpus --seed 20261211
./build/energy_ledger analyze --ledger /tmp/energy-corpus/ledger.txt \
  --out /tmp/energy-report.json
python3 tools/verify_acceptance.py --root "$PWD" \
  --ledger /tmp/energy-corpus/ledger.txt \
  --truth /tmp/energy-corpus/ground_truth.json \
  --report /tmp/energy-report.json \
  --binary "$PWD/build/energy_ledger" \
  --verification-out /tmp/acceptance.json
```

## 生成更大规模语料

```bash
./build/energy_ledger generate-corpus \
  --out artifacts/corpus/stress \
  --seed 20261212 \
  --buildings 1 \
  --meters 120 \
  --days 92 \
  --slots 4

time ./build/energy_ledger analyze \
  --ledger artifacts/corpus/stress/ledger.txt \
  --out artifacts/runs/stress-report.json
```

生成器是确定性的；相同种子和参数会覆盖生成相同台账。`--buildings > 1` 时，
常规计量点按楼栋生成，边界专项和重复登记集中在第一栋楼。

## 分析自有 ELT1 台账

将真实台账整理为 `docs/protocol.md` 定义的 ELT1 文本，至少包含：

- `@meta` 与误差档；
- `@building`、`@category`；
- 每个登记的 `@meter`；
- 每个时段的 `@reading`，含 `prev`、`reading`、`multiplier`、`category`、
  `period`、`source` 和班次标记；
- 现场校表分项占比 `@calibration-share`；
- 如需核对重复登记，提供 `@manual-merge`；
- 如需声明已知跳变校正，提供 `@error-event` 和 `@field-correction`。

然后运行：

```bash
./build/energy_ledger analyze --ledger /path/to/ledger.txt --out report.json
```

若输入缺少校表占比，内核仍输出原始复算、边界、冲突和误差扫描，但偏差/趋势
方向验收需要台账或外部对照提供 `@calibration-share`。

## 报告解读

- `recomputation.mismatches` 应为 0；若不为 0，优先检查小数精度、乘率和
  `recorded_kwh` 口径。
- `source_conflicts[]` 给出需核对的人工/远传时段；`followups[]` 是补抄清单。
- `merges[]` 给出重复计量点采用的登记来源和唯一电量；`matches_manual` 表示
  与 `@manual-merge` 是否勾稽。
- `boundary_events[]` 说明每种异常的处置方式和贡献；`finite=false` 表示实现
  或输入处理需要修复。
- `sweeps[].shares` 是各误差档最终分项占比；`raw_shares` 保留校正前响应。
- `jumps[]` 中 `stage=raw_error_contribution` 是诊断到的候选台阶；
  `stage=final_estimate` 才是最终占比序列中的未解释跳变。
- `followups[].jump_ids` 与 `jumps[].followup_ids` 双向关联，可据此生成
  需补抄的计量点和时段清单。

## 退出码

| 命令 | 退出码 | 含义 |
|---|---:|---|
| `generate-corpus` / `analyze` 成功且内部检查通过 | 0 | 成功 |
| `analyze` 发现复算不一致、未解释最终跳变或非有限输出 | 3 | 报告已生成但验收语义未通过 |
| 用法、文件或协议错误 | 2 | 输入或环境错误 |
| `energy_tests` / `energy_gtest` / `ctest` | 0/1 | 测试全部通过/存在失败 |
| `verify_acceptance.py` | 0/1 | 22 项验收全部通过/存在失败 |
