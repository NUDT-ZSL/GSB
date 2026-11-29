"""固定种子的确定性样本生成：频道、参会者、消息与字幕片段。"""

import random

SEED = 20261130

N_CHANNELS = 6
N_PARTICIPANTS = 12
N_MESSAGES = 600

KEYWORDS = [
    "议程", "预算", "排期", "风险", "复盘",
    "需求", "上线", "回滚", "值班", "客户",
]

VOCAB = [
    "确认", "同步", "跟进", "阻塞", "评审", "对齐", "迁移", "灰度",
    "告警", "扩容", "降级", "验收", "排期", "口径", "留痕", "申诉",
]


def generate(conn):
    rng = random.Random(SEED)

    channels = [(cid, "频道-%02d" % cid) for cid in range(1, N_CHANNELS + 1)]
    conn.executemany("INSERT INTO channels VALUES (?, ?)", channels)

    participants = [(pid, "参会者-%02d" % pid) for pid in range(1, N_PARTICIPANTS + 1)]
    conn.executemany("INSERT INTO participants VALUES (?, ?)", participants)

    # 每个频道维护一条单调递增的逻辑时刻序列，消息按频道轮转追加，
    # 因此主键顺序与 (channel_id, logical_time) 并不完全一致。
    next_time = {cid: rng.randint(1, 20) for cid, _ in channels}
    messages = []
    for seq in range(N_MESSAGES):
        channel_id = (seq % N_CHANNELS) + 1
        next_time[channel_id] += rng.randint(1, 6)
        speaker_id = rng.randint(1, N_PARTICIPANTS)
        keyword = rng.choice(KEYWORDS)
        content = " ".join(rng.choice(VOCAB) for _ in range(rng.randint(3, 8)))
        messages.append((
            seq + 1,
            channel_id,
            speaker_id,
            next_time[channel_id],
            keyword,
            "msg-%04d %s" % (seq + 1, content),
        ))
    conn.executemany(
        "INSERT INTO messages VALUES (?, ?, ?, ?, ?, ?)", messages
    )

    captions = []
    caption_id = 1
    for message_id, _, _, logical_time, _, _ in messages:
        if rng.random() < 0.4:
            continue
        start = logical_time * 1000 + rng.randint(0, 200)
        for _ in range(rng.randint(1, 3)):
            duration = rng.randint(400, 2400)
            captions.append((
                caption_id,
                message_id,
                start,
                start + duration,
                "字幕片段-%05d" % caption_id,
            ))
            caption_id += 1
            start += duration + rng.randint(50, 300)
    conn.executemany("INSERT INTO captions VALUES (?, ?, ?, ?, ?)", captions)

    conn.commit()
    return {
        "channels": len(channels),
        "participants": len(participants),
        "messages": len(messages),
        "captions": len(captions),
    }
