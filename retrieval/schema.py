"""表结构、候选复合索引清单与数据库初始化。"""

import sqlite3

DDL = [
    """
    CREATE TABLE channels (
        channel_id INTEGER PRIMARY KEY,
        name       TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE participants (
        participant_id INTEGER PRIMARY KEY,
        name           TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE messages (
        message_id   INTEGER PRIMARY KEY,
        channel_id   INTEGER NOT NULL REFERENCES channels(channel_id),
        speaker_id   INTEGER NOT NULL REFERENCES participants(participant_id),
        logical_time INTEGER NOT NULL,
        keyword      TEXT NOT NULL,
        content      TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE captions (
        caption_id INTEGER PRIMARY KEY,
        message_id INTEGER NOT NULL REFERENCES messages(message_id),
        start_ms   INTEGER NOT NULL,
        end_ms     INTEGER NOT NULL,
        text       TEXT NOT NULL
    )
    """,
]

# 候选复合索引清单（检索内核只允许在这份清单内做访问路径裁决）。
CANDIDATE_INDEXES = [
    ("idx_msg_channel_time", ("channel_id", "logical_time")),
    ("idx_msg_speaker_time", ("speaker_id", "logical_time")),
    ("idx_msg_channel_speaker_time", ("channel_id", "speaker_id", "logical_time")),
    ("idx_msg_time", ("logical_time",)),
]

MESSAGE_COLUMNS = ("message_id", "channel_id", "speaker_id", "logical_time", "keyword", "content")


def init_db(db_path):
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA foreign_keys = ON")
    for stmt in DDL:
        conn.execute(stmt)
    for name, cols in CANDIDATE_INDEXES:
        conn.execute(
            "CREATE INDEX %s ON messages (%s)" % (name, ", ".join(cols))
        )
    conn.commit()
    return conn
