from __future__ import annotations

from .model import ResourceCategory


REASON_OFFLINE_NO_RENEWAL = "OFFLINE_NO_SUBSEQUENT_RENEWAL"
REASON_BOUNDARY_RENEWAL = "BOUNDARY_RENEWAL_AT_DEADLINE"
REASON_PREEMPTED_RENEWAL = "SAME_TIME_TIMEOUT_PREEMPTED_RENEWAL"
REASON_LEASE_EXPIRED = "LEASE_EXPIRED_NO_RENEWAL"
REASON_CHUNK_FIRST_EXPIRED = "CHUNK_FIRST_LEASE_EXPIRED"

REASON_LABELS = {
    REASON_OFFLINE_NO_RENEWAL: "终端离线后始终没有有效续约",
    REASON_BOUNDARY_RENEWAL: "续约恰在到期边界到达；到期判定为时刻大于等于到期时刻，本次续约不被接受",
    REASON_PREEMPTED_RENEWAL: "同一逻辑时刻的超时事件序号更早，先完成超时判定并释放，后续续约被忽略",
    REASON_LEASE_EXPIRED: "租约到达声明到期时刻，最近一次续约后未再刷新",
    REASON_CHUNK_FIRST_EXPIRED: "首条资料分片激活会话后始终无续约，租约到期",
}

CATEGORY_ACTION_LABELS = {
    ResourceCategory.UPLOAD_CHANNEL: "释放上传通道占位",
    ResourceCategory.DEVICE_LOCK: "释放设备锁",
    ResourceCategory.SNAPSHOT_HANDLE: "关闭并释放快照句柄",
}


def event_summary(event) -> str:
    payload = event.payload or {}
    role = payload.get("scenario_role")
    extra = ""
    if event.type.value == "renewal":
        extra = f" token={payload.get('renewal_token', '-')}"
    elif event.type.value == "chunk":
        extra = f" shard={payload.get('shard_id', '-')} bytes={payload.get('bytes', '-')}"
    elif event.type.value == "offline":
        extra = f" reason={payload.get('reason', '-')}"
    elif event.type.value == "timeout":
        extra = f" scheduler={payload.get('scheduler', '-')}"
    role_text = f" role={role}" if role else ""
    return f"seq={event.seq} @{event.time_ms}ms {event.type.value}{role_text}{extra}"
