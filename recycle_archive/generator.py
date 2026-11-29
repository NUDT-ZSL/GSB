"""固定种子的样本凭证与事件流生成。

不依赖外部服务：照片由随机字节本地生成，并刻意制造跨版本/跨包件的
重复内容以验证内容寻址去重与引用计数。
"""

import random

from .common import sha256_hex

SEED = 20261130
BASE_TS = "2026-10-01T08:00:00"

CATEGORIES = ("废纸", "废塑料", "废金属")
SCALES = ("SCALE-01", "SCALE-02", "SCALE-03")
INSPECTORS = ("质检员-甲", "质检员-乙", "质检员-丙")

# 包件号 -> 版本数（部分包件经历退回重包，形成重包链）
VERSION_PLAN = {
    "PKG-001": 3,
    "PKG-002": 2,
    "PKG-003": 1,
    "PKG-004": 2,
    "PKG-005": 1,
    "PKG-006": 3,
    "PKG-007": 1,
    "PKG-008": 2,
}


def _shift_ts(base_ts, days, minutes):
    from datetime import datetime, timedelta

    moment = datetime.strptime(base_ts, "%Y-%m-%dT%H:%M:%S")
    moment += timedelta(days=days, minutes=minutes)
    return moment.strftime("%Y-%m-%dT%H:%M:%S")


def generate():
    """返回 (vouchers, events)，同一种子下结果完全确定。"""
    rng = random.Random(SEED)
    vouchers = []
    events = []
    event_seq = 0
    blob_seq = 0

    # 预生成两块共享照片内容，制造跨包件/跨版本去重场景
    shared_photos = [
        rng.randbytes(rng.randint(1200, 5000)) for _ in range(2)
    ]
    previous_photo = None

    for package_index, (package_id, version_count) in enumerate(VERSION_PLAN.items()):
        category = CATEGORIES[package_index % len(CATEGORIES)]
        gross = rng.randint(8000, 60000)
        tare = rng.randint(200, 1500)
        impurity = rng.randint(5, 60)
        moisture = rng.randint(5, 80)
        inspector = INSPECTORS[package_index % len(INSPECTORS)]

        for version_no in range(1, version_count + 1):
            # 重包版本调整部分字段，部分字段刻意保持不变以验证摘要复用
            if version_no > 1:
                gross += rng.randint(-1200, 2400)
                tare += rng.randint(-120, 200)
                if version_no % 2 == 0:
                    impurity += rng.randint(-8, 12)
                if version_no == 3:
                    moisture += rng.randint(-10, 15)

            gross = max(gross, tare + 1000)
            impurity = max(0, min(impurity, 999))
            moisture = max(0, min(moisture, 999))

            inspect_ts = _shift_ts(
                BASE_TS,
                days=(package_index * 3 + (version_no - 1) * 12),
                minutes=package_index * 7 + version_no * 13,
            )

            # 多版本包件的最早基线使用独立照片，保证回收路径能演示
            # 引用计数归零与字节释放；每隔一个重包版本直接复用上一版照片，
            # 其余版本少量复用共享照片，验证内容寻址去重与引用计数
            if version_count >= 3 and version_no == 1:
                photo = rng.randbytes(rng.randint(3000, 9000))
            elif version_no > 1 and version_no == 3:
                photo = previous_photo
            elif version_no > 1 and rng.random() < 0.45:
                photo = shared_photos[rng.randrange(len(shared_photos))]
            else:
                photo = rng.randbytes(rng.randint(800, 9000))
            previous_photo = photo

            blob_seq += 1
            voucher = {
                "package_id": package_id,
                "version_no": version_no,
                "category": category,
                "gross_g": gross,
                "tare_g": tare,
                "scale_no": SCALES[package_index % len(SCALES)],
                "impurity_pm": impurity,
                "moisture_pm": moisture,
                "inspector": inspector,
                "inspect_ts": inspect_ts,
                "photo_blob_id": blob_seq,
                "photo_content": photo,
                "photo_digest": sha256_hex(photo),
                "parent_version": version_no - 1 if version_no > 1 else None,
            }
            vouchers.append(voucher)

            event_seq += 1
            event_type = "create" if version_no == 1 else "repack"
            events.append(
                {
                    "seq": event_seq,
                    "event_type": event_type,
                    "package_id": package_id,
                    "version_no": version_no,
                    "event_ts": inspect_ts,
                }
            )

    return vouchers, events


def write_generated(conn, vouchers, events):
    for voucher in vouchers:
        conn.execute(
            """
            INSERT INTO raw_photo_blobs(blob_id, content, sha256)
            VALUES (?, ?, ?)
            """,
            (
                voucher["photo_blob_id"],
                voucher["photo_content"],
                voucher["photo_digest"],
            ),
        )
        conn.execute(
            """
            INSERT INTO raw_vouchers(
                package_id, version_no, category, gross_g, tare_g, scale_no,
                impurity_pm, moisture_pm, inspector, inspect_ts, photo_blob_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                voucher["package_id"],
                voucher["version_no"],
                voucher["category"],
                voucher["gross_g"],
                voucher["tare_g"],
                voucher["scale_no"],
                voucher["impurity_pm"],
                voucher["moisture_pm"],
                voucher["inspector"],
                voucher["inspect_ts"],
                voucher["photo_blob_id"],
            ),
        )

    import json

    for event in events:
        conn.execute(
            """
            INSERT INTO events(seq, event_type, package_id, version_no,
                               payload, event_ts, applied)
            VALUES (?, ?, ?, ?, ?, ?, 0)
            """,
            (
                event["seq"],
                event["event_type"],
                event["package_id"],
                event["version_no"],
                json.dumps({"reason": "退回重包" if event["event_type"] == "repack" else "首次打包"},
                           ensure_ascii=False),
                event["event_ts"],
            ),
        )
    conn.commit()
