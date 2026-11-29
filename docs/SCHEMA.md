# 输入数据规范

所有 JSON 均为普通对象/数组，无第三方依赖。未列出的额外字段会被保留在原始对象中，但不参与核验。

## 工程文件

```json
{
  "schema_version": 1,
  "project_id": "theatre-sync-20261130",
  "seed": 20261130,
  "master": {
    "generator_id": "master-tc-01",
    "format": "25",
    "start_timecode": "00:00:00:00",
    "frame_interval_ms": 40,
    "timeline_start_ms": 0,
    "timeline_end_ms": 20000,
    "stream": [
      {
        "seq": 0,
        "logical_time_ms": 0,
        "timecode": "00:00:00:00",
        "format": "25",
        "source_id": "master-a"
      }
    ],
    "anomalies": [
      {
        "anomaly_id": "loss-800ms",
        "kind": "timecode_loss",
        "logical_time_ms": 5760,
        "duration_ms": 800,
        "last_timecode": "00:00:05:19",
        "resume_timecode": "00:00:06:15"
      }
    ]
  },
  "devices": [],
  "windows": [],
  "events": [],
  "degradation_groups": []
}
```

- `master.format`：主时码帧率标记。
- `master.stream`：主时码帧；按 `logical_time_ms` 排序并使用。
- `master.anomalies.kind`：`timecode_loss`/`loss`、`timecode_jump`/`jump`、`source_switch`/`switch`。
- 即使没有显式 `anomalies`，也会从主时码帧间隔、时码差和 `source_id` 变化检测丢失、跳变和源切换。

## 设备台账

```json
{
  "device_id": "lx-a",
  "name": "Lighting Console A",
  "category": "lighting",
  "vendor": "LumenWorks",
  "timecode_format": "25",
  "input_interface": "LTC",
  "lock_timeout_ms": 420,
  "holdover": {
    "policy": "freewheel",
    "internal_format": "30",
    "max_holdover_ms": 4000,
    "drift_ppm": 25000
  },
  "compensation_ms": 0,
  "degradation": {
    "group": "lighting",
    "priority": 10
  }
}
```

必须字段：

- `device_id`
- `timecode_format`（或 `format`）
- `input_interface`（或 `interface`）
- `lock_timeout_ms`

可选的 `encoding`/`timecode_encoding` 可显式声明 `drop_frame` 或 `non_drop_frame`；它可把裸帧率标记 `29.97` 归一为 `29.97df`/`29.97ndf`。`drop_frame: true/false` 也可作为等价简写。

支持接口别名：LTC/SMPTE LTC/timecode in、MTC/MIDI、Art-Net、OSC、SDI、AES、AES67、Dante、GPIO、synthetic。

保持策略：

- `freewheel`/`flywheel`/`holdover`/`jam`
- `none`/`stop`/`stop_on_loss`

缺少 `lock_timeout_ms`、帧率标记无法识别、内部格式无法识别或输入接口无法识别时，该设备进入 `rejected`，其余设备继续处理。

## 时间窗口

```json
{
  "window_id": "W3",
  "name": "Main vocal",
  "start_ms": 7500,
  "end_ms": 11000,
  "depends_on": ["W2"]
}
```

`depends_on` 表示当前窗口受上游窗口影响。增量重算时，上游受影响会传播到依赖它的下游窗口。

## 触发事件

```json
{
  "event_id": "E03",
  "name": "Holdover cue",
  "at_timecode": "00:00:06:05",
  "window_id": "W2",
  "tolerance_ms": 35,
  "devices": ["lx-a", "lx-b"],
  "device_compensation_ms": {
    "lx-b": 20
  }
}
```

- `at_timecode` 使用主时码帧率解析。
- 时码值可为 `HH:MM:SS:FF`/`HH:MM:SS;FF` 标签、整数帧号，或带 `frame_number`/`frames` 的对象。
- `expected_ms`/`at_ms` 可作为无时码事件的回退输入。
- `devices` 省略时对所有已接受设备触发。
- `tolerance_ms` 省略时默认 25ms，并写入差异清单。
- 标量 `compensation_ms` 会应用到事件选择的全部设备；映射形式为逐设备补偿。

## 降级组

```json
{
  "group_id": "lighting",
  "strategy": "priority_failover",
  "devices": ["lx-a", "lx-b"],
  "switch_on": ["loss", "jump", "source_switch"],
  "switch_delay_ms": 0,
  "continuation": "last_valid_plus_elapsed",
  "holdover_ms": 2000
}
```

设备排序首先使用设备台账的 `degradation.priority`，其次是 `device_id`。若组中只有一台设备，目标设备写为 `holdover:<group>`。

## 遥测文件

```json
{
  "schema_version": 1,
  "project_id": "theatre-sync-20261130",
  "reports": [
    {
      "seq": 1000,
      "device_id": "lx-a",
      "logical_time_ms": 6000,
      "heartbeat": true,
      "reported_lock": "locked",
      "received_timecode": null,
      "received_format": "25",
      "internal_timecode": "00:00:06:00",
      "internal_format": "30",
      "source_id": "master-a"
    }
  ],
  "triggers": [
    {
      "seq": 50000,
      "device_id": "lx-a",
      "event_id": "E01",
      "fired_at_ms": 3004.693,
      "fired_timecode": "00:00:03:04",
      "fired_format": "30",
      "source_id": "master-a"
    }
  ]
}
```

- `received_timecode` 缺失/null 表示该上报没有有效接收时码。
- `internal_timecode` 用于计算内部保持时钟偏差；缺失时按声明 `drift_ppm` 从最近有效时码估算。
- `reported_lock` 可为 `locked`、`unlocked`、`unknown` 或布尔值。
- 触发上报若没有 `fired_at_ms`，可由 `fired_timecode` 换算。
- 同一 `(device_id, seq)` 的上报、同一 `(device_id, event_id)` 的触发会去重；冲突内容按规范指纹稳定选择。

## 补丁文件

```json
{
  "schema_version": 1,
  "patches": [
    {
      "patch_id": "programme-rev2",
      "revision": 2,
      "operations": [
        {
          "op": "update_event",
          "event_id": "E04",
          "fields": {
            "tolerance_ms": 60
          }
        },
        {
          "op": "set_event_compensation",
          "event_id": "E03",
          "device_id": "lx-b",
          "value_ms": 20
        }
      ]
    }
  ]
}
```

支持操作：

- `update_event`：合并事件字段
- `set_event_compensation`：设置事件内逐设备补偿
- `set_device_compensation`：设置设备全局补偿
- `update_window`：合并窗口字段
- `set_device_timeout`：设置设备锁定超时
- `update_device`：合并设备字段
- `nop`/`noop`

补丁按 `(revision, patch_id)` 排序。相同 revision 出现多个不同 patch id 会被拒绝。
