# 织物组织档案分块流式解析架构

## 目标不变量

- 同一固定字节流在五类切分下，事件顺序、路径、文档序号、归属和坐标必须与整块参考一致。
- 所有坐标锚定原始字节流；切分位置只影响到达时机，不影响坐标。
- 语法错误必须给出错误类别和原始字节锚点；截断输入必须给出确定性裁决。
- 100 MB、5,000+ 文档批次中，逐字节到达路径吞吐不低于同批基准 0.70 倍，峰值 RSS 不超过 128 MB。

## 处理管线

`generator.py` 生成固定种子字节流；`schemes.py` 生成五类切分；`parser.py` 的 `StreamParser` 接收任意块或逐字节值。外部字节可进入 64 KiB 聚合窗口，`DocumentFramer` 增量识别 `<?xml` 文档边界，随后 `DocumentEventParser` 对每个完整文档段执行 Expat 命名空间解析。`ByteCharIndex` 提供 UTF-8 字节到字符坐标，`reference.py` 按生成器已知文档跨度构造整块参考，`verify.py` 用独立解码映射复核坐标，`ledger.py` 导出 JSONL、CSV、锚点和跨方案对照。

## 分帧与归属

分帧器使用正则一次扫描 CDATA、注释、处理指令和 `<?xml` marker。CDATA 或注释中的字面 marker 不会触发文档切分；被块边界切开的 marker 保留在 `pending` 中。发现下一个 marker 时，前一段包含前一文档及其后空白间隔，因此前一文档末尾事件不会归入后一文档。最后一段在 `close()` 时裁决。

## 坐标与事件

- `start.byte_start` 是开标签 `<` 偏移，`byte_end` 是开标签 `>` 后一位。
- 普通 `end` 覆盖闭合标签；自闭合 `end` 复用开标签范围。
- `text` 聚合连续字符数据；`cdata_start` 和 `cdata_end` 分别覆盖 `<![CDATA[` 与 `]]>`。
- `error` 使用 Expat `CurrentByteIndex` 作为字节锚点，记录 code 和标准错误名。
- 全局坐标等于文档段原流起点加段内坐标；独立校验使用 `str.decode()` 后的字符起始表。

## 错误与边界裁决

当前生成器覆盖 Expat code 4（invalid token）、7（mismatched tag）、11（undefined entity）。EOF 时的 code 3/5/6/20 归类为截断。`close()` 的裁决依次为：无文档且空/仅空白为 `empty_stream`；末文档截断为 `truncated_doc`；仅一个完整文档为 `single_doc`；两个及以上完整文档为 `closed`。

## 资源策略

Expat 承担 C 级 XML 解析；Python 层只归一化事件。逐字节 API 可内部聚合到 64 KiB 窗口，但语义仍等价于逐字节投喂。每个文档解析后断开 Expat handler 引用环，账目流式写入文件，不在内存保留 100 MB 事件列表。基准每行在独立子进程运行，RSS 取 `ru_maxrss` 与 `VmHWM` 较大值。

## 复现

```bash
python3 -m unittest discover -s tests
python3 -m fabric_stream.cli acceptance
python3 -m fabric_stream.cli boundary
python3 -m fabric_stream.cli benchmark
./scripts/run_acceptance.sh
```
