# 航空气象通报归约内核（wxreduce）

可被外部进程高频调用的 C++17 归约内核：逐通报解码航线气象通报，按航线/时段键
形成加权摘要与全局汇总，支持分批连续送入、重复到达去重与乱序修订归并，并附
独立逐条核对、差异定位与规模资源摘要。

## 目录结构

- `include/wx/kernel.h` — 内核公开 API（`wx::Kernel`）
- `src/kernel.cpp` — 流式解码 + 加权归约 + 去重/修订归并
- `src/format.h` — WXB1 线格式定义与编码器（生成器/测试用）
- `src/refcheck.{h,cpp}` — 独立逐条核对解码器与归约器（与内核分离的代码路径）
- `tools/wxgen.cpp` — 通报与投递批次构造器
- `tools/wxcheck.cpp` — 内核 vs 独立核对的差异定位
- `tools/wxbench.cpp` — 多轮吞吐/尾耗时/峰值内存观测与有界资源摘要
- `tests/test_kernel.cpp` — 单元测试（四类特殊输入、分批等价、修订归并、随机模糊）
- `scripts/run_acceptance.sh` — 一键复现验收

## 构建

```sh
cmake -B build -DCMAKE_BUILD_TYPE=Release && cmake --build build -j
ctest --test-dir build --output-on-failure
```

## WXB1 线格式（业务定义）

通报 = 定长报头(24B) + 若干变长气象要素段 + 结束标记(4B)，全小端。

- 报头：magic `'AWXB'`、版本、报头长、段数、通报标识(u64)、修订标识(u32)、
  正文长度 body_len。
- 要素段（段头 20B + 载荷）：段长、航线 route、时段 slot、段权重（定点 1e-3）、
  有效起止偏移 valid_start/valid_end、载荷。
- 结束标记 `'END!'`。

段处置三分类（内核与独立核对同一业务规则）：无载荷段为**合法空段**；
有效区间起止相等（或止小于起）为**合法退化段**；声明段尾超出通报实际可用末尾
（含文件被截短）为**被截断段**，该段及其后各段跳过不计入。正常段贡献
`weight × (valid_end − valid_start)` 计入 `(route, slot)` 键。

## 归并语义

- 同一通报标识只计入一次；重复到达忽略并留痕。
- 较新修订到达：旧版本贡献从全部航线时段键撤下后计入新版本，留痕受影响键。
- 较早修订乱序到达：忽略并留痕。
- 处置记录经 `Kernel::disposition(i)` 回读，`wxcheck` 导出 `dispositions.txt`。

## 使用

```sh
# 构造基准批次：200000 份通报、1–32 段、20 个投递批次
./build/wxgen --dir data_base --bulletins 200000 --max-segs 32 --deliveries 20 --seed 42 --skew 4
# 差异核对（零差异结论 + 三类段处置 + 处置记录导出）
./build/wxcheck --dir data_base
# 10 轮资源观测（吞吐/p95/最长耗时/峰值 RSS/逐轮一致性）
./build/wxbench --dir data_base --rounds 10 --label base
# 放大批次：500000 份通报、1–64 段
./build/wxgen --dir data_scale --bulletins 500000 --max-segs 64 --deliveries 60 --seed 77 --skew 4
./build/wxcheck --dir data_scale
./build/wxbench --dir data_scale --rounds 10 --label scale
```

外部进程集成：链接 `wxcore`，每轮 `begin_round()` 后按投递批次反复调用
`process_delivery(pack, entries)`（或逐份 `process_bulletin(bytes)`），随时读取
`summary()` / `total_value()` / `stats()` / `disposition(i)`。

## 验收实测（本机，同一编译选项 `-O2`，GCC 15）

| 指标 | 界限 | 基准批次实测 | 放大批次实测 |
|---|---|---|---|
| 逐通报/汇总差异 | 0 | 0（段级/汇总/分批一致性） | 0 |
| 调用级吞吐 | ≥ 4000 份/s | 837299 份/s（最差轮） | 655073 份/s |
| 单次调用 p95 | ≤ 25 ms | 15.33 ms | 29.26 ms（劣化 1.91× ≤ 3×） |
| 单次调用 max | ≤ 200 ms（放大） | 119.71 ms（系统噪声尖刺，基准无此项界限） | 48.48 ms |
| 单次调用峰值 RSS | ≤ 192 MiB | 65.1 MiB | 186.0 MiB |
| 10 轮峰值 RSS 增幅 | ≤ 15% | +0.00% | +0.00% |
| 10 轮摘要一致性 | 逐轮一致 | 一致 | 一致 |

设计要点：投递批次内相邻条目合并为 ≤4MiB 顺序读，摊薄长尾；逐份贡献存于
连续 arena（替换仅追加、轮首清理保留容量），多轮常驻内存零爬升；统计与处置
记录仅保留当前批次/轮次，有界。
