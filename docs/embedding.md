# 内核嵌入示例

公共头文件在 `include/wxarchive/`，只依赖 C++20 标准库和 Linux `pread/fsync`。

## 写入

```cpp
#include "wxarchive/archive.hpp"

wxarchive::ArchiveOptions options;
options.archive_path = "/data/wx/run.wxa";
options.arrival_index_path = "/data/wx/run.wxi";
options.frame_index_path = "/data/wx/run.wxf";  // 可选
options.offsets_path = "/data/wx/run.offsets.jsonl";
options.dispositions_path = "/data/wx/run.dispositions.jsonl";
options.revisions_path = "/data/wx/run.revisions.jsonl";
options.summary_path = "/data/wx/run.summary.json";
options.write_offsets_jsonl = false;  // 需要时用 export-offsets
options.write_frame_index = false;    // 需要时再生成加速索引
options.work_dir = "/dev/shm";        // 可选，临时外部排序文件

wxarchive::ArchiveWriter writer(options);

wxarchive::Arrival arrival;
arrival.arrival_id = "gateway-0001";
arrival.message_id = "METAR-ZBAA-202612111200";
arrival.revision = "2";
arrival.body = "METAR ZBAA 111200Z 18008KT 9999 Q1013=";
arrival.complete = true;
arrival.source_start = 0;
arrival.source_end = arrival.body.size();

const auto receipt = writer.append(arrival);
if (receipt.decision == wxarchive::Decision::archived) {
  // receipt.offset / receipt.length 已可立即用于本批内回读。
}

const auto summary = writer.finish();
```

`append()` 对预期内的截断/越界返回 `pending_continuation` 或
`rejected_uncodable`，不抛出业务异常；文件系统错误和调用顺序错误抛出
`std::runtime_error`。一个 writer 实例只应由一个线程调用。

## 随机回读

```cpp
#include "wxarchive/archive.hpp"

wxarchive::ArchiveReader reader(
    "/data/wx/run.wxa",
    "/data/wx/run.wxi",
    "");  // 空路径表示不使用 .wxf 加速索引

const auto result = reader.read_arrival(17);
// result.index.offset / result.index.length
// result.header.field_presence + 六个字段值
// result.body 为原始正文
```

读取器用 `pread` 只触碰目标帧；未生成 `.wxf` 时，`read_frame()` 扫描 `WIX1`
定位帧序号。待续或拒绝的到达不会返回伪造正文，而是报告明确状态。

## 封批产物

- `finish()` 之前归档与索引已追加，但文本报表和修订归属在 `finish()` 时封口。
- `finish()` 可重复调用，后续只返回同一摘要。
- `durable_finalize=true` 会对归档、索引和报表调用 `fsync`。
- `summary.max_append_ns` 为追加路径线程 CPU 时间，
  `summary.max_append_wall_ns` 为墙钟时间，二者同时保留。
