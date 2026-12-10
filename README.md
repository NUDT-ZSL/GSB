# AeroWX 通报交换网关

面向多源 METAR/TAF/SPECI 字节流的流式内核与示例入口。项目从零实现，
无网络、账号、外部数据库或 GPU 依赖；输入按原始网络到达偏移分块，
输出逐通报边界、修订归属、正文、转播/重复/拒绝裁定及可定位的留档锚点。

## 快速开始

```bash
make test

# 生成 4800 条、约 25 MiB 的稀疏档语料及独立真值
./build/aerowx-gateway generate \
  --data data/corpus.bin --reference data/corpus.ref --count 4800

# 五档切分逐字段比较，要求 differing_records=0
./build/aerowx-gateway compare \
  --input data/corpus.bin --reference data/corpus.ref --profile all

# 同批五档性能、尾耗时和内存摘要
./build/aerowx-gateway bench \
  --input data/corpus.bin --reference data/corpus.ref \
  --profile all --density sparse

# 逐通报 JSONL 与 8 MiB 滚动审计留档
./build/aerowx-gateway parse \
  --input data/corpus.bin --records data/records.jsonl \
  --audit data/audit.jsonl

# 一键复跑全部验收摘要
scripts/acceptance.sh
```

若系统默认 `g++` 是失效包装器，`make` 会默认使用
`/usr/bin/g++-15`；也可显式设置 `CXX`。`/tmp` 空间不足时，
`scripts/acceptance.sh` 已把编译临时目录放到工作区内。

## 报文格式

规范语法、偏移定义、转义/UTF-8 规则、拒绝类别和切分档见
`docs/FORMAT.md`。核心格式为：

```text
METAR KJFK REV0001
<正文，反斜杠转义下一个字节>
=
```

未转义的独立 `=` 行是结束标记；`\=` 是正文。空白行可出现在通报之间。
修订标识从头部 token 取得并记录绝对锚点；`TAF AMD ZSPD` 与
`METAR KJFK REV0001` 两种归属均支持。

## 裁定规则

* 完整合法且首次出现的站点-修订组合：`accepted`，可转播。
* 同站点同修订的后续完整副本：`duplicate_superseded`，保留审计但不可
  转播，并指向首条完整通报。政策固定为“首条完整通报胜出”，因此可转播
  集合唯一且与参照的站点-修订对应关系一致。
* 歧义结束标记、转义中途 EOF、仅转义结束标记、截断/非法 UTF-8、缺失
  结束标记等：`rejected`，给出类别和原始字节锚点，由值班员据此确定补发
  范围。
* 块边界截断的通报保留在单一活动待续状态；后续字节到达后收束为原通报，
  不拆成两条，也不丢弃。`finish()` 后 `pending_after_finish` 必须为 0。

## 五档切分与真值

`compare` 每次从同一文件重新切分，不驻留整批输入：

* `byte`：逻辑 1 字节块；
* `escape`：每个反斜杠后断开；
* `utf8`：每个多字节字符首字节后断开；
* `burst`：512 KiB 大块；
* `junction`：参照记录的起止交界。

相邻的逻辑小块在传输边界可无损合并为连续内核跨度，以去掉人为回调
开销；字节顺序、解析状态、逻辑块计数和所有原始偏移不变。真实单字节
API 仍由逐字节单元测试覆盖。

## 留档与指标

`--audit` 是长期边界档案：硬上限 8 MiB，超过软上限后仅保留最近 2000
条普通明细，被拒锚点独立保留。每条明细包含起止/正文原始区间、结束标记
字节、修订锚点与归属规则、裁定、重复目标、拒绝类别/锚点。`--records`
仅用于可选的全量验证导出，不是长期档案。

`bench` 摘要逐档记录逻辑块数、总吞吐、99 分位、最长块和峰值 RSS，并给出
相对 `burst` 的吞吐比与各项界限判定。内存序列脚本比较
`2000/4000 × sparse/dense`，要求峰值增幅不超过 1.5 倍。

## 已实测验收

本机 WSL Ubuntu + GCC 15、Release + LTO、4800 条约 25 MiB 语料：

* 稀疏档与稠密档五档逐字段比较：`4800/4800` 条，差异均为 `0`；
* 异常语料：`false_broadcast=0`、`false_reject=0`，待续收束后为 `0`；
* 五档吞吐均不低于突发大块档的 0.7 倍（本机最低实测约 `0.81`）；
* 突发档 99 分位约 `1.2 ms`（稀疏）、`1.5 ms`（稠密），最长块均低于
  `25 ms`；
* 峰值 RSS 约 `6 MiB`，显著低于 `192 MiB`；2000/4000 增长序列摘要由
  `scripts/acceptance.sh` 重新生成。

具体数值以 `artifacts/acceptance/` 中带切分档、条数、密度和批次字节数的
JSONL 摘要为准。

## 工程结构

* `src/gateway.cpp`：增量状态机、转义/UTF-8 待续、结束标记判定、恢复、
  去重和偏移重组。
* `src/runner.cpp`：五档切块、吞吐/尾耗时/内存测量。
* `src/generator.cpp`：独立真值语料生成器，不调用解析器产生参照。
* `src/reference.cpp`：逐字段比较与首个差异字节定位。
* `src/output.cpp`：JSONL 决策导出与 8 MiB 审计滚动留档。
* `tests/test_main.cpp`：边界、异常、乱序、审计、生成真值集成测试。

## 约束说明

* 输入正文按 UTF-8 校验；若上游使用其他多字节编码，需先转换或关闭严格
  UTF-8 校验。
* 偏移重组默认窗口 24 MiB，用于覆盖常见的网络乱序窗口；超出窗口会明确
  失败并记录 `REORDER_GAP`/容量错误，不会静默拼错。
* 去重按站点与修订标识，不含报文类型；一行内的 `METAR`/`TAF` 文本不会
  被误判为修订标识。
* 结束标记严格定义为未转义的独立 `=` 行。若业务源允许未转义的裸 `=`
  出现在正文行首，应先按本规范转义。
