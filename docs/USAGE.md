# LDF/1 流式配方调用裁决内核

## 构建与测试

```bash
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release -DCMAKE_CXX_COMPILER=/usr/bin/g++ \
  -DGTest_DIR=/home/liang/.local/gtest-1.17/lib/x86_64-linux-gnu/cmake/GTest
cmake --build build -j"$(nproc)"
ctest --test-dir build --output-on-failure
```

一键执行构建、单元测试和端到端/黄金回归/性能验收：

```bash
bash scripts/run_acceptance.sh
```

只跑正确性矩阵、跳过重复性能测量：

```bash
python3 tools/verify_acceptance.py --skip-perf \
  --report artifacts/runs/our-acceptance-report-fast.json
```

ASan/UBSan：

```bash
cmake -S . -B build-asan -DCMAKE_BUILD_TYPE=Debug -DCMAKE_CXX_COMPILER=/usr/bin/g++ \
  -DGTest_DIR=/home/liang/.local/gtest-1.17/lib/x86_64-linux-gnu/cmake/GTest -DLDF_ENABLE_ASAN=ON
cmake --build build-asan -j"$(nproc)"
ctest --test-dir build-asan --output-on-failure
```

## CLI

```bash
./build/ldf_cli process \
  --input artifacts/corpus/matrix/stream.bin \
  --out-dir artifacts/runs/example-whole \
  --label matrix-whole --chunk-mode whole

./build/ldf_cli process --input stream.bin --out-dir out-byte --chunk-mode byte
./build/ldf_cli process --input stream.bin --out-dir out-fixed --chunk-mode fixed --chunk-size 64
./build/ldf_cli process --input stream.bin --out-dir out-burst --chunk-mode burst
./build/ldf_cli process --chunk-mode chunk-dir --chunks-dir chunks/matrix/marker --out-dir out-replay
```

`chunk-dir` 只读取目录中的 `chunk_*.bin`，忽略 `plan.json`，按文件名数字序或字典序回放，
并用累计字节偏移生成每个块的 `index/start/end`。

输出文件：

- `ledger.jsonl`：每个调用标识一条账目，顺序为调用首次出现顺序。
- `dispatch.jsonl`：错误切点前已闭合调用的指令，按调用闭合偏移分组排序。
- `rejected-fragments.jsonl`：错误生效点之后的业务记录拒绝账。
- `summary.json`：计数、错误帧/尾部信息、输出字节数、峰值 RSS 与耗时。

## 协议与裁决口径

- 记录为换行分隔的制表符字段；块边界可落在键名、JSON 转义、UTF-8 汉字或记录中间。
  裁决器维护跨块行缓冲，在完整行到达时裁决，并以完成该行的块作为决策块。
- `CALL BEGIN` 建立调用；`PARAM` 的 `u8` 值直接保留 UTF-8，`json-string`
  解码外层 JSON 字符串字面量；`CMD` 的 `json` 字段后是原始 JSON payload。
- `ERR` 帧格式为 `ERR\t<code>\t<category>\t<target_call_id>\t<message>`，
  生效点为帧起始字节偏移。遇到错误行时，所有在途已准入调用收束为 `error_rejected`。
- 错误帧之后的 `PARAM/CALL/CMD` 全部进入拒绝片段；已闭合调用不回退、不改写，
  其命令在闭合时按闭合顺序写入 `dispatch.jsonl`。
- 流尾无换行且截断在 JSON 转义内时识别为 `json_escape_sequence`，在途调用收束为
  `eof_incomplete`；错误之后的尾截断优先记为错误后拒绝。
- 账目包含调用区间、终结区间和所在分块偏移；三个 JSONL 总量即单轮账目字节数，
  当前压力批约 14.05 MiB，低于 24 MiB 限制。

## 验证

`tools/verify_acceptance.py` 对整块、逐字节、固定切块、标记/转义/UTF-8/积压目录回放、
随机切点和关键边界切点做等价验证，并与工作区保留的 canonical 黄金 JSONL 逐字段比对。
最近完整运行为 88/88 检查通过；Release 峰值 RSS 约 34 MiB，
7 组配对压力/合法耗时中位数比约 1.77。
