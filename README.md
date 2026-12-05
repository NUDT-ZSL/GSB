# 野外测点块卷降级读取工具

面向断电后的固定宽度条带块卷，提供确定性样本生成、未完成写入识别、静默损坏定位、XOR 重建、读重定向、基准逐读比对和断点续作。实现仅使用 Python 3 标准库。

## 快速开始

```bash
python3 -m station_volume generate --work-dir runtime --seed 20261206
python3 -m station_volume analyze --work-dir runtime
python3 -m station_volume inspect --work-dir runtime
```

等价的入口还包括 `python3 run.py ...`。默认生成 12 条带、4 个数据块、1 个尾部校验块、每块 1024 字节块体。

```bash
python3 -m station_volume generate \
  --work-dir runtime \
  --seed 20261206 \
  --stripes 12 \
  --data-blocks 4 \
  --parity-position 4 \
  --body-length 1024
```

`--parity-position` 是条带内的物理块号，必须小于 `data_blocks + 1`。`body_length` 必须是记录长度 128 的整数倍，标准样本才能生成逐记录读请求。

## 目录约定

```text
runtime/
├── sample/
│   ├── config.json
│   ├── manifest.json
│   ├── volume-healthy.img
│   └── volume-damaged.img
├── state.json
├── rebuilt/
│   └── sNNN-bNNN.body
└── reports/
    ├── block_inventory.json
    ├── stripe_classification.json
    ├── reconstruction.json
    ├── read_redirect_table.json
    ├── read_verification.json
    ├── read_verification.md
    ├── summary.json
    └── summary.md
```

`sample/` 可由固定种子重复生成。`config.json`、`manifest.json`、两份块映像在种子和参数相同时逐字节一致。`manifest.json` 同时保存注入点、写入序列、读请求、预期损坏块与预期重建块。

## 块格式

- 块头固定 72 字节，网络字节序，字段依次为：8 字节 magic、条带号、物理块号、64 位写入序列号、写入完成标记、块体长度、32 字节 SHA-256 块体摘要、11 字节保留区。
- 块体是定长记录序列。标准样本每条记录 128 字节，包含 16 字节记录键、写入序列、记录序号、载荷长度和确定性载荷。
- 每条带有一个校验块，其块体为全部数据块块体逐字节 XOR。

## 损坏分类

- **未完成写入候选**：条带内数据块的完成标记数量不等于配置的数据块数。
- **静默损坏**：块头有效，但重算块体 SHA-256 与块头登记摘要不一致。
- **未完成条带内损坏**：摘要不符块的同时属于未完成写入条带，逐块标记 `damage_in_incomplete_stripe=true`。
- **单块可纠正**：一个数据块损坏且校验块、其余数据块均健康；或仅校验块损坏且全部数据块健康。
- **多块损坏**：同一数据条带出现两个或更多异常块，归入联合重建类别。
- **不可恢复**：布局不自洽、校验块不可用、或数据块丢失数超过单校验块 XOR 的可解上限。工具不会输出伪造内容。

单个 XOR 校验块最多提供 1 个数据块丢失的自由度。若同一数据条带有两个数据块丢失，线性方程不足，必须判为不可恢复；这是布局本身的信息上限，而不是实现近似。

## 重建与验证

对单数据块损坏，使用同条带校验块与其余健康数据块做 XOR；对单校验块损坏，使用全部健康数据块重新编码校验块。重建结果发布前必须再次计算 SHA-256，并与损坏块头中登记的原摘要一致；不一致则不写出 `.body` 文件。

读请求的卷偏移按物理块布局换算为条带号、块号与块内偏移。命中健康块读原映像；命中已重建块读 `rebuilt/*.body` 对应偏移；未重建的损坏/未提交块报降级失败。报告会逐请求列出重定向路径与来源：

- `original`：原健康块
- `rebuilt`：重建块
- `degraded_failure`：降级失败

最终以 `volume-healthy.img` 为独立基准，逐请求比较记录键、块体摘要和字节内容。差异归因使用 `damage_localization_error`、`rebuilt_content_error`、`redirect_mapping_error`。预期内的不可恢复块读取失败单列为 `expected_degraded_failure`，不会误报为内容被改变。

## 状态与续作

状态文件保存卷/配置/清单 SHA-256 指纹、块布局、逐条带分类、已重建块清单、重定向表、比对结果与统计。状态写入采用同目录临时文件加原子替换。

```bash
# 确定性模拟在完成 1 个新重建块后中断
python3 -m station_volume analyze \
  --work-dir runtime \
  --interrupt-after-rebuilds 1

# 再次运行，自动校验指纹并复用已有重建结果
python3 -m station_volume analyze --work-dir runtime
```

也支持真实 `SIGINT` / `SIGTERM`。处理会在当前重建目标完成后落盘，并以 `130` / `143` 退出。续作只补建尚未成功的条带/块。若当前损坏卷、完好卷、配置或样本清单的指纹与状态文件不一致，工具会拒绝沿用旧 `rebuilt/` 结果并从头处理。完成后的状态文件与一次完整运行逐字段等价。

## 统计口径

- `damage_list_count`：静默损坏块数加布局异常块数。
- `rebuild_attempt_count`：进入重建的目标总数。
- `successful_rebuild_count` / `rebuilt_block_count`：通过摘要复核并已发布的块数。
- `unrecovered_damaged_block_count`：损坏清单中未被成功重建的块数。
- 读放大：扫描卷、重建所需健康块和实际供给读请求的字节总量 / 逻辑请求字节。
- 写放大：重建时按块步长计的逻辑写入字节 / 成功重建块体字节。

这些计数由同一份确定性状态导出；续作会复用已复核重建体，因此最终统计与完整运行一致。CLI 另行打印本次实际写入的新重建块数和复用块数。

## 测试

```bash
python3 -m unittest discover -v
```

测试覆盖固定种子逐字节复现、损坏定位、重建内容与健康映像一致、多块损坏拒绝伪造、映射边界、续作等价和状态指纹不匹配时拒绝复用。
