# 巡检机器人位姿修正求解内核 — 设计与复现说明

## 交付物

| 路径 | 说明 |
| --- | --- |
| `src/kernel_avx.h` | 交付内核 AVX2+FMA 快速路径（n=4/6/8 SPD 求逆） |
| `src/kernel.cpp` / `src/kernel.h` | 内核入口、C ABI、标量回退、带主元降级路径 |
| `build/libspdsolve.so` | 共享库，外部进程经 `spd_inverse()` 高频调用 |
| `src/reference.cpp` | 参考实现（教科书式 Gauss-Jordan，性能基线） |
| `src/generator.cpp` | 固定种子批次/调用帧/独立真值生成器 `genbatch` |
| `src/runner.cpp` | 基准运行器：逐次计时 + 误差档案 + 吞吐/尾耗时/内存 |
| `src/verify.cpp` | 达标校验器 |
| `scripts/acceptance.sh` | 一键验收（`make acceptance`） |
| `examples/c_client.c` | 外部进程经共享库调用的最小示例 |

## 构建与运行

```bash
make              # 构建 build/ 下全部产物(默认 /usr/bin/g++, 可 make CXX=... 覆盖)
make acceptance   # 完整验收: 生成批次 -> 5 次重复确定性 -> 交错测量对比 -> 多档检查
```

手动复现单次测量：

```bash
build/genbatch --seed 42 --sizes 4,6,8 --batch-size 4096 \
  --near-singular-ratio 0.3 --repeats 30 --out-dir data/r30
build/runner --impl kernel --frames data/r30/frames.bin --truth data/r30/truth.bin \
  --repeats 30 --warmup 1 --archive results/k.archive --perf results/k.perf
build/runner --impl reference ...   # 同机同输入顺序的基线
build/verify --kernel results/k.perf --reference results/r.perf
```

外部进程调用（C ABI）：

```c
unsigned flags = spd_inverse(int n, const double* a, double* ainv);  // 见 src/kernel.h
```

## 输入格式（外部调用帧 / 真值）

小端二进制，定义见 `src/common.h`：

- `frames.bin`：头（magic `SPDFR01`、版本、帧数）+ 逐帧 `{u32 id, u32 n, double a[n*n]}`（行主序）。
- `truth.bin`：头（magic `SPDT01`）+ 逐条 `{u32 id, u32 n, u32 ref_flags, u32 pad, double inv[n*n]}`。
- `meta.txt`：种子、规模档、批大小、近奇异比例、重复次数回执。

矩阵批次由固定整数种子经 splitmix64 确定性生成（`src/generator.cpp`）：

- 满秩类：`A = s·L·Lᵀ`，条件数 ≲ 1e3；
- 近奇异类：`A = s·Q·D·Qᵀ`，λmin = 10^-u（u∈[7.0,7.5]），条件数 ≳ 3e6；
  小特征向量各分量 |v_i| ≥ 0.17，保证逆矩阵所有元素同量级，逐元素相对误差判据处处有意义。
- 独立真值：long double（80-bit 扩展精度）Gauss-Jordan 部分主元求逆，
  与交付内核算法完全独立；参考标记由真值按判据计算后随 `truth.bin` 落盘。

## 判据（与参考实现一致）

- 逐元素相对误差：`|K_ij − T_ij| / max(|T_ij|, ‖T‖∞·1e-6) ≤ 1e-6`。
- 病态/降级标记：`kappa_hat = ‖A‖∞·‖A⁻¹‖∞ > 1e6` 时置位（两类矩阵条件数相距
  阈值 300 倍以上，double 内核与 long double 参考判据必然一致）。
- 残差指标：`‖A·A⁻¹ − I‖∞`，随档案逐矩阵记录。

## 内核设计

- 快速路径（`src/kernel_avx.h`）：无主元 LDLᵀ 分解 + 逐列求解 `A·x = e_j`。
  对称矩阵行主序载入即得列向量寄存器组，分解无需转置；L 以严格下三角
  （对角置零）保存，前代/回代无需掩码；L 的转置用 4x4 块转置网络得到；
  `‖A‖∞`、`‖A⁻¹‖∞` 在载入/写出阶段以车道归约顺带完成。全程无堆分配、无开方。
  无主元 LDLᵀ 对 SPD 向后稳定，κ≤1e8 时前向误差 ~1e-8 量级，远低于 1e-6 容差，
  因此近奇异矩阵不需要走慢速路径，吞吐随近奇异比例基本不降级。
- 降级路径：主元比 `d_k/maxdiag < 1e-10`（数值上真正危险）时改走带对角主元的
  LDLᵀ（标量），作为病态输入的安全网。
- 非 AVX2 平台：编译期回退到等价标量快速路径（`src/kernel.cpp`）。
- 参考实现：Gauss-Jordan 部分主元求逆，每次调用堆分配增广矩阵，`-O2` 通用基线
  （交付内核 `-O3 -march=native`）。

## 测量方法学

- 计时延迟阶段：逐次调用 `clock_gettime(CLOCK_MONOTONIC)` 夹测，产出 p95 与
  最长单次墙钟耗时；逐矩阵误差/标记档案同时写出（纯函数结果，逐字段可重放 diff）。
- 吞吐阶段：同一输入顺序、无逐次插装的紧循环，按 512 帧块夹测整批求解时间
  （插装开销 <0.1ns/帧），文件 I/O 在计时区间外；流式读取使内存占用与批大小解耦。
- 峰值常驻内存：`/proc/self/status` 的 `VmHWM`；另记录预热后与结束 `VmRSS`
  以检查高频连续调用下无内存持续增长。
- 抗噪：验收脚本对吞吐类指标做内核/参考交错测量取 3 轮中位数；
  确定性档单次运行 ≥41 万次调用以平抑瞬时调度干扰。

## 输出档案（可复读、可重放对照）

- `*.archive`：逐调用一行
  `round id n rel_err residual flag_ill flag_deg ref_ill ref_deg flag_match pass`，
  全部字段为输入的确定函数，同一输入重复执行逐字段一致（验收中 5 次 diff 验证）。
- `*.perf`：实现、调用量、吞吐、p95/最长耗时（µs）、VmHWM、最大相对误差、
  最大残差、标记不一致数、失败数、预热/结束 RSS。

## 验收覆盖（`scripts/acceptance.sh`）

1. 固定种子批次生成（ratio 0 / 30% / 4 倍批大小三档）；
2. 同一输入 5 次重复：档案逐字段一致、吞吐波动 ≤ 中位数 10%；
3. 内核 vs 参考（≥10 万次调用）：误差 ≤1e-6、标记一致、吞吐 ≥3x、
   p95 ≤0.5x、最长 ≤1.5x、VmHWM ≤256MB；
4. 近奇异 0→30%：误差仍 ≤1e-6、错误标记数 0、吞吐下降 ≤35%；
5. 批大小 4 倍：VmHWM 增长 ≤1.5 倍、无内存持续增长；
6. 边界行（首行/末行/近奇异行）档案字段抽查，全部 `pass=1`。
