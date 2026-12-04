"""默认确定性案例的设备角色与链路段布局。"""

from __future__ import annotations

from typing import Any

SEGMENT_NAMES = {
    "SEG-LOOP-A": "本地回环 A 段（采集设备→分析主机）",
    "SEG-LOOP-B": "本地回环 B 段（采集设备→分析主机）",
}

ROLE_SPECS: list[dict[str, str]] = [
    {
        "device_id": "DEV-RTO",
        "role": "rto_short",
        "segment_id": "SEG-LOOP-A",
        "branch": "rto_too_short_pseudo_retransmit",
        "description": "首事件往返时延超过初始 RTO，但数据与确认均未丢失，触发伪超时重传。",
    },
    {
        "device_id": "DEV-ACK",
        "role": "ack_loss",
        "segment_id": "SEG-LOOP-A",
        "branch": "ack_loss_pseudo_timeout",
        "description": "首事件数据到达，首个确认被注入丢弃，超时后重传并由重复到达触发新确认。",
    },
    {
        "device_id": "DEV-LOSS",
        "role": "consecutive_loss_recovered",
        "segment_id": "SEG-LOOP-B",
        "branch": "consecutive_data_loss_recovery",
        "description": "原始发送与前两次重传连续被链路丢弃，第三次重传成功。",
    },
    {
        "device_id": "DEV-REORD",
        "role": "reorder_window",
        "segment_id": "SEG-LOOP-B",
        "branch": "fast_retransmit_and_reorder_out_of_window",
        "description": "乱序块产生 3 个重复确认触发快速重传，另一个序号超出重组窗口被丢弃。",
    },
    {
        "device_id": "DEV-DEAD",
        "role": "loss_abandoned",
        "segment_id": "SEG-LOOP-A",
        "branch": "persistent_loss_abandoned",
        "description": "原始发送和全部重传均被确定性丢包，达到上限后段被标记放弃。",
    },
]

ANCHOR_CAUSE = {
    "rto_short": "rto_too_short_pseudo_retransmit",
    "ack_loss": "ack_loss_pseudo_timeout",
    "consecutive_loss_recovered": "true_link_loss",
    "reorder_window": "reorder_within_window_and_out_of_window",
    "loss_abandoned": "true_link_loss",
    "reorder_block": "reorder_within_window_and_out_of_window",
    "filler": "background_injection",
    "baseline": "background_injection",
}


def device_spec_for_index(index: int) -> dict[str, Any]:
    if index < len(ROLE_SPECS):
        return dict(ROLE_SPECS[index])
    device_number = index + 1
    segment_id = "SEG-LOOP-A" if index % 2 == 0 else "SEG-LOOP-B"
    return {
        "device_id": f"DEV-BASE-{device_number:02d}",
        "role": "baseline",
        "segment_id": segment_id,
        "branch": "background_seeded_stream",
        "description": "固定种子生成的常规采集设备与背景注入。",
    }
