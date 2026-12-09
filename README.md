# glyph-gc

本地字库版本链存储、引用闭包回收裁决内核、并发读取验证器和审计复核工具。

实现只使用 Rust 标准库与仓库内文件，不依赖数据库、外部 crate、网络服务或进程随机哈希。

## 构建与测试

```bash
cargo build --release
cargo test
cargo clippy --all-targets -- -D warnings
```

仓库内 `.cargo/config.toml` 在当前 x86_64 Linux 环境把链接器指向 `/usr/bin/gcc`，用于绕开用户级损坏的 `cc` 包装器。其他 Linux 环境如系统路径不同，可删除该配置或改成对应编译器。

## 快速运行

完整验收会生成 24 组闭包流、6 万版本主负载、两轮重复运行和动态两阶段回收：

```bash
cargo run --release -- acceptance --out artifacts/acceptance
```

当前默认种子与负载的结果见 `artifacts/acceptance/report.gsb`，关键结果：

```text
result=PASS
closure_streams=24
closure_stream_versions=52800
closure_verdict_mismatches=0
large_version_count=60000
large_verdict_mismatches=0
independent_orphan_count=52246
reclaimed_count=52246
residual_orphan_count=0
occupancy_drop_percent=87.077
read_total=482724
read_success_rate=1.000000
baseline_p99_ns=14525
concurrent_p99_ns=9974
p99_ratio=0.686678
audit_sample_checked=200
audit_sample_consistent=200
audit_all_consistent=60000
repeat_diff_fields=0
dynamic_misreclaimed=0
dynamic_final_coverage_missing=0
dynamic_final_coverage_mismatched=0
```

可使用较小参数快速检查流程，但正式门槛默认值不会降低：

```bash
cargo run --release -- acceptance \
  --streams 3 --stream-versions 200 \
  --versions 5000 --drafts 200 \
  --reads 2000 --workers 4 \
  --out artifacts/smoke
```

## CLI

```bash
# 固定种子生成事件流
cargo run --release -- generate \
  --seed 20261209 --versions 60000 --drafts 800 \
  --out artifacts/generated/events.gsb

# 仅做独立引用闭包裁决，输出逐版本审计和保护账目
cargo run --release -- analyze \
  --events artifacts/generated/events.gsb \
  --out artifacts/analyze

# 在线内核执行一次分批 GC，输出前后占用、审计、保护账目
cargo run --release -- gc \
  --events artifacts/generated/events.gsb \
  --out artifacts/gc --batch 128

# 新进程仅凭落盘事件与审计独立复算，默认抽查 200 条
cargo run --release -- verify \
  --events artifacts/acceptance/run-a/events.gsb \
  --audit artifacts/acceptance/run-a/audit.gsb \
  --protection artifacts/acceptance/run-a/protection.gsb \
  --sample 200

# 本地回环服务
cargo run --release -- service \
  --events artifacts/generated/events.gsb \
  --bind 127.0.0.1:8099 \
  --out artifacts/service
```

`generate --no-final-refs` 可省略末尾的批量样张/字距声明。

## 事件格式

文件头为 `GSB-EVENTS-V1`，每行一条事件，字段用 TAB 分隔。

| 类型 | 字段 | 语义 |
| --- | --- | --- |
| `E` | `seq version draft glyph parent advance outline kerning point_count` | 提交字形草稿版本；`parent` 为 `-` 或父版本号 |
| `K` | `seq source target1,target2,...` | 覆盖字距表 `source` 所引用的字形版本集合；`-` 表示空 |
| `P` | `seq source target1,target2,...` | 覆盖样张引用 `source` 所引用的字形版本集合；`-` 表示空 |
| `W` | `seq proof_source` | 撤销整个样张引用声明 |
| `R` | `seq draft` | 撤回草稿；该草稿全部版本进入撤回态 |
| `M` | `seq from_draft to_draft` | 将源草稿合并到目标草稿；源草稿全部版本进入已合并态 |

`E` 中 `point_count` 必须与轮廓点对数一致。轮廓与字距字符串按确定性哈希写入审计；最后有效 `E` 声明就是读取核对时使用的轮廓和字距内容。

## 裁决规则

最终状态仅由事件重放得出：

1. `E` 更新版本内容与草稿最新头版本。
2. `K/P` 覆盖对应来源的引用目标集合，`W` 删除对应样张来源。
3. `R` 将草稿及其中所有版本标记为撤回、非活跃。
4. `M` 将源草稿及其中所有版本标记为已合并到目标、非活跃。
5. 某版本被任一有效 `K` 或 `P` 直接引用时裁决为 `reference-protected`。
6. 否则，仅当它是活跃、未撤回、未合并草稿的最新头版本时裁决为 `reachable`。
7. 其余版本裁决为 `reclaimed`。

在线内核与 `closure` 模块分别维护状态，两个实现不共享裁决逻辑；验收会在回收前后逐版本比较二者。

## 并发与读取保证

- 版本记录不可变，读取返回字段和哈希快照。
- 前台读取使用受保护版本不可变快照；后台 GC 只按当前引用反表检查并分批移除孤儿。
- GC 每批重新检查引用保护，新增引用或新草稿头不会被误删。
- 验收集先测量无 GC 的 8–16 版本批量读取基线，再启动多读取线程与 GC 线程。
- 读取集合覆盖全部保护版本，基线轨迹与并发轨迹逐行比对；任何缺字、丢失版本或内容矛盾都会使 `trace_mismatches` 非零。

## 输出产物

`artifacts/acceptance/`：

- `report.gsb`：总体验收指标与 `PASS/FAIL`。
- `closure/`：24 组种子流、逐版本审计和汇总。
- `run-a/`、`run-b/`：同一事件流与读取计划的两次完整运行。
- `dynamic/`：第一轮保护检查、继续编辑、第二轮回收及最终覆盖检查。

单次运行目录中：

- `events.gsb`：输入事件流。
- `audit.gsb`：`A` 行逐版本裁决，包含父版本、草稿头、活跃/合并/撤回、引用来源、三类裁决、内容哈希和回收标记。
- `protection.gsb`：`R` 行引用保护关系，`V` 行全部保留版本及最终内容摘要。
- `baseline-read-trace.gsb`、`read-trace.gsb`：无 GC 与并发 GC 下同请求读取对照。
- `storage-baseline.gsb`、`storage-before.gsb`、`storage-after.gsb`：同一逻辑字节口径的占用摘要。
- `audit-verification.gsb`：跨会话独立复算的 200 条抽查与全量结果。
- `run.gsb`：该次运行的并发、覆盖和审计摘要。

存储摘要中的 `logical_bytes` 只统计保留在版本存储中的轮廓、字距和版本元数据；紧凑审计账另存于审计文件，不计入版本占用，保证回收前后统计口径一致。

## 本地服务协议

服务只监听指定本地地址，按行收发命令：

```text
PING
READ 1,2,3
PROTECTED
STATS
GC
AUDIT <path>
PROTECTION <path>
SUMMARY
SHUTDOWN
```

`READ` 返回 `OK version:glyph:content_hash:advance:kerning_hash,...`。`GC` 完成后自动把 `audit.gsb`、`protection.gsb`、`storage-after.gsb` 写入 `--out` 目录。服务启动后会把实际监听地址写入 `service-address.gsb`。
