# chessstream — 残局候选分支流的任意切分接收内核

面向对弈分析服务的接入侧 C++17 内核：上游推理进程把“残局候选局面 +
着法评估”按分支连续拼接成一条 UTF-8 字节流（字段含中文着法名与转义
引号），网络分块到达。本工程保证在**任意字节切分形态**下，增量交付的
局面树节点集合、父子归属与根→节点祖先路径，与整段一次处理逐节点一致；
局部畸形只拒收所属分支并给出原因类别与字节区间；缺结束标记的挂起分支
在流结束时有唯一终态且不被推送；同时满足吞吐、确认时延与峰值内存门限，
并产出配送账目与回查记录。

题面原文保留在 [`docs/task-spec.md`](docs/task-spec.md)；线协议见
[`docs/protocol.md`](docs/protocol.md)，设计与实测指标见
[`docs/architecture.md`](docs/architecture.md)，操作见
[`docs/usage.md`](docs/usage.md)。

## 快速验证

```bash
scripts/run_acceptance.sh        # 配置 + Release 构建 + ctest(50 单测 + 全量验收)
# 或分步：
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release -DCMAKE_CXX_COMPILER=/usr/bin/g++
cmake --build build -j"$(nproc)"
ctest --test-dir build --output-on-failure
./build/chess_acceptance --artifact-dir artifacts/runs --corpus-dir artifacts/corpus
```

`chess_acceptance` 退出码 0 即全部硬性检查通过；证据在
`artifacts/runs/acceptance-report.json` 与 `artifacts/runs/summary.txt`。

## 覆盖的验收点

- **规模与五种切分**：确定性生成 27 MiB（区间 24–32）、2700 分支
  （2000–3000）、每分支 20–40 节点、约 8.1 万节点，含中文着法名与
  `\"` 转义引号；在逐字节、半标记中断、多字节字符中断、分支交界中断、
  突发大块（另加转义中部、高频小块、64 KiB 批块、交错共九种）下，
  与整段对照的 missing / misattached / duplicate / field 差异均为 0；
  每形态另有约 20 个“已读字节 R → 可查询分支 = `confirmOffset ≤ R`”
  前缀检查点，小语料含逐字节前缀与全部 UTF-8 内部切点穷举。
- **时点对应**：每个分支的首次可查询位置是规范流中 `E` 行末绝对偏移，
  跨切分形态完全相同且单调；干净满规模流挂起分支数为 0，时点不随到达
  节奏倒退。
- **畸形隔离**：27 个叶子分支注入结构/编码/语义/完整性/引用各类畸形，
  被拒分支的原因码、类别、字节区间、最后已交付节点与生成计划逐项一致；
  80,348 个干净节点零丢失，相邻分支归属与路径不变；故障流在 byte/
  boundary/burst 下与整段 outcome 完全一致；末尾缺 `E` 分支唯一收束为
  `PENDING`。
- **性能与内存**（Release，WSL Ubuntu，24 核；门限由独立子进程测量）：
  整批吞吐约 78–127 MiB/s（≥8）；64 KiB 批块 p95 确认等待 ≈0.5 ms、
  高频小块 ≈0.04 ms（限 120 ms）；突发大块 p95 ≈13.5 ms（限 200 ms、
  吞吐 ≥5 MiB/s）；逐字节 2835 万次喂入约 28 MiB/s；各形态子进程峰值
  RSS 76–196 MiB（限 384）。线性扫描 + 摊销压缩消除了大块下的 O(n²)
  缓冲搬移。
- **四类边界**：空输入 → 空树确定结论；单分支 25 节点 → 唯一 COMPLETE；
  30 分支 ×25 节点局面标识全部同值 → 750 节点不去重、祖先路径正确；
  整块畸形 → 0 分支 + 明确 incident 拒绝原因与区间，逐字节结论一致；
  无崩溃、无无限挂起。
- **回查与账目**：`branch_audit_*.jsonl` / `incidents_fault.jsonl`
  可定位每个被拒/挂起分支的最后已交付节点、原因类别与字节区间；
  `delivery_ledger_*.jsonl` 每分支一条（最终态 + 祖先路径根），2700 行
  约 154 KiB（≤256 KiB），另有 40 字节/条的定长二进制账目。

## 工程结构

- `include/chessstream/`、`src/`：`protocol`（UTF-8/转义/CRC/文法）、
  `model`、`store`（树与路径/快照 diff）、`receiver`（流式状态机）、
  `scheduler`（切分形态）、`generator`（确定性语料与故障计划）、
  `runner`（执行/计时/检查点）、`ledger`（账目与审计落盘）。
- `tools/`：`chess_gen`、`chess_bench`、`chess_acceptance`、`chess_cli`。
- `tests/`：GoogleTest 50 个用例（协议、树与分叉路径、十形态参数化等价、
  每字节前缀、故障隔离、边界、账目、性能）。
- `CMakeLists.txt`：C++17、`-Wall -Wextra -Wpedantic`、FetchContent
  GoogleTest v1.17.0（可用 `-DCHESSSTREAM_GTEST_SRC` 离线复用），
  `ctest` 含 `chess_tests` 与 `full_acceptance`。

## 说明

线协议为本实现按题面语义自定义并在 `docs/protocol.md` 完整公开；资料由
工程自带生成器按业务负载确定性产出，切分与到达形态由接收侧测试/基准
调度器决定，符合题面“输入来源为符合题面定义的本地资料，切分与到达形态
由执行者在接入内核接收侧按业务负载决定”的运行条件。
