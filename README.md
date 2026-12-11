# LDF/1 冷冻干燥配方调用流裁决内核

面向连续字节流的 C++17 流式裁决库与 CLI：在任意分块边界下，按字节偏移重建
`LDF/1` 调用记录，保证多字节中文、JSON 转义、键名/标记内部切分不改变裁决结果；
并正确处理执行端错误帧生效点、错误后残余片段、闭合指令顺序和 EOF 截断收束。

原始业务题面保存在 [`docs/task-prompt.md`](docs/task-prompt.md)，详细协议和验证说明见
[`docs/USAGE.md`](docs/USAGE.md)。

## 快速开始

```bash
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release -DCMAKE_CXX_COMPILER=/usr/bin/g++ \
  -DGTest_DIR=/home/liang/.local/gtest-1.17/lib/x86_64-linux-gnu/cmake/GTest
cmake --build build -j"$(nproc)"
ctest --test-dir build --output-on-failure

bash scripts/run_acceptance.sh
```

单个样本：

```bash
./build/ldf_cli process \
  --input artifacts/corpus/matrix/stream.bin \
  --out-dir /tmp/ldf-matrix \
  --chunk-mode whole
```

回放任意分块目录：

```bash
./build/ldf_cli process \
  --chunk-mode chunk-dir \
  --chunks-dir artifacts/runs/acceptance-work/chunks/matrix/marker \
  --out-dir /tmp/ldf-marker
```

## 工程结构

- `include/ldf/adjudicator.hpp`：核心数据结构与流式裁决器接口。
- `src/adjudicator.cpp`：跨块行重组、调用状态机、错误切点、闭合排序、EOF 收束和拒绝账。
- `src/json_codec.cpp`：制表符字段切分与 JSON 字符串转义/`\u` 解码。
- `src/json_output.cpp`：与审计账目 schema 对齐的紧凑 JSONL/摘要输出。
- `tools/ldf_cli.cpp`：`whole`、`byte`、`fixed`、`burst`、`chunk-dir` 五种喂块方式。
- `tests/test_adjudicator.cpp`：GoogleTest 边界与状态机测试。
- `tools/verify_acceptance.py`：多档切分等价、黄金 JSONL 回归、随机/关键切点和性能验收。
- `scripts/run_acceptance.sh`：构建、CTest 与端到端验收一键入口。

## 已验证口径

- 矩阵与四个边缘形态在整块、逐字节、固定 7/64/4096、标记内部、转义中间、UTF-8 汉字中间、
  积压大块和定向同块碰撞切分下，账目/指令/拒绝记录与 canonical 整块结果逐字段一致。
- 14.4 MB 压力批与 10.0 MB 合法批的 192/4288 条调用语义对账一致；错误切点保持在
  字节 `10029684`，120 条闭合调用和 360 条已交付指令不回退、不改写。
- 完整 `tools/verify_acceptance.py` 最近结果为 88/88 通过；ASan/UBSan 单元测试和
  高风险 CLI 路径无报错。
- Release 进程峰值 RSS 约 34 MiB，压力/合法配对耗时中位数比约 1.77；单轮账目约
  14.05 MiB，低于 64/96 MiB 内存档和 24 MiB 账目上限。
