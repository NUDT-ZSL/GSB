# COW 快照卷内核（科研评审资料卷）

纯 Python 标准库实现的写时复制（Copy-on-Write）快照卷内核：从同一份只读卷映像
装载块布局与快照父链，建立可沿父链回溯的版本索引，逐块解析读取请求，
依据子快照与活动读者裁决删除、核算引用计数与可回收空间，并由独立遍历参考
实现逐块比对，输出可核对的卷空间账目。全程不修改卷映像源文件，状态持久化
到本地，支持反复运行与重启续跑。

## 目录结构

```
cow-volume/
├── src/
│   ├── main.py              # 运行入口：run / invalid / restart
│   └── cowv/
│       ├── errors.py        # 稳定 E_xxx 业务码与可定位上下文
│       ├── models.py        # 卷、快照、覆盖写、请求等数据结构
│       ├── loader.py        # 卷装载 + 父缺失/成环/重复/根校验
│       ├── index.py         # 增量版本索引与逐块解析
│       ├── walker.py        # 独立遍历参考实现（不使用索引）
│       ├── refs.py          # 引用计数与保留依据
│       ├── deletion.py      # 删除裁决、依赖排序、延迟回收归属表
│       ├── audit.py         # 两套实现逐块比对
│       ├── accounts.py      # 卷空间账目与恒等式校验
│       ├── store.py         # 原子持久化
│       └── engine.py        # 端到端编排，重启续跑
├── samples/generate_samples.py   # 固定样本生成器
├── data/                    # 卷映像、分阶段输入、非法卷样本（固定文件）
├── tests/test_core.py       # 标准库 unittest 测试
└── runtime/                 # 运行后生成：state.json 与各阶段报告
```

## 运行

```bash
python3 samples/generate_samples.py     # 生成固定样本（已随仓库提供）
python3 src/main.py run                 # 干净状态依次运行 phase1..phase4
python3 src/main.py invalid             # 校验三份非法卷，输出 E_xxx 定位
python3 src/main.py restart             # 阶段间重启续跑演示
python3 -m unittest discover -s tests   # 单元测试
```

## 卷与物理块模型

- 快照声明包含 `sid`、`parent`、`logical_time` 与 `overwrites` 覆盖写列表。
- 物理块由 `owner#逻辑块号` 唯一标识（如 `s5#0`），每块记录实际 `size`。
- 视图解析：从请求快照沿父链回溯，取链路上最近一次覆盖该逻辑块的物理块；
  链路上无覆盖则为未分配块，返回空值而不是错误。
- 版本索引在装载时按父链增量物化每份快照的完整 `lba -> 物理块` 映射；
  独立遍历参考实现（`walker.py`）不读取该索引，每次直接扫描原始覆盖写记录。

## 引用计数、删除与回收

- 引用来源仅两类：存活快照视图可见的块、以某视图登记的活动读者。
- 删除阻断条件：存在未删除子快照（`E_DELETE_BLOCKED_CHILD`，附子快照标识）
  或存在活动读者（`E_DELETE_BLOCKED_READER`，附读者标识）。
- 一批删除按父链深度排序，子快照先于父快照裁决；输入乱序不影响依赖顺序。
- 允许删除后重算引用，仅回收“属主已删除且引用计数归零”的独占块，
  并写入延迟回收归属表（记录释放指令、释放快照、块与实际大小）。
- 已回收块保留版本归属但读值不可再解析，读取返回 `E_BLOCK_RECLAIMED`。

## 稳定业务码

| 业务码 | 触发场景 |
| --- | --- |
| `E_DUPLICATE_SNAPSHOT` | 快照编号重复 |
| `E_PARENT_MISSING` | 父快照标识在卷中不存在 |
| `E_PARENT_CYCLE` | 父链回溯成环（附成环路径） |
| `E_NO_ROOT` / `E_MULTI_ROOT` | 无根快照 / 多个根快照 |
| `E_VIEW_NOT_FOUND` | 读取/读者事件引用不存在的快照视图 |
| `E_SNAPSHOT_NOT_FOUND` | 删除指令引用不存在的快照编号 |
| `E_SNAPSHOT_DELETED` | 对已删除快照重复删除 |
| `E_DELETE_BLOCKED_CHILD` | 存在未删除子快照 |
| `E_DELETE_BLOCKED_READER` | 存在活动读者 |
| `E_BLOCK_RECLAIMED` | 读取命中已回收块 |
| `E_VOLUME_CHANGED` | 卷映像摘要与持久化状态不一致 |

每个错误均携带 `context`（快照编号、块号、请求编号、源文件等定位信息）。

## 持久化与重启

- 运行状态写入 `runtime/state.json`（原子替换），含已删除快照、已回收块、
  活动读者、全部读取结果、删除裁决、延迟回收归属表与已完成阶段。
- 卷映像以 SHA-256 摘要锚定，重启续跑时校验源文件未被修改；
  已阻断的删除在重启后仍为阻断态，已回收块不会被重新解析出读值。
- 已完成阶段在重启时幂等跳过，后续阶段继续累积处理。

## 空间账目恒等式

每份快照统计块覆盖数、引用计数合计、仍被引用块数、已回收块数与已回收字节。
全局恒等式：

```
逐快照已回收字节之和 == 已回收块按实际大小累计 == 各删除指令释放字节之和
```

报告中以 `space_invariant_ok` 给出布尔校验结果，样本运行下恒为 `true`。
