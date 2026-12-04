"""资源版本存储服务（Resource Version Store）。

为水电站检修平台的水轮机监测配置提供基于 ``resourceVersion`` 的
乐观并发控制：更新请求必须携带客户端持有的版本号，服务端比对当前
存储版本后接受（版本递增 + 内容原子替换）或拒绝（HTTP 409 + 冲突
审计），并保留逐请求裁决与诊断记录。
"""

__version__ = "1.0.0"

SCHEMA_VERSION = 1
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8765
DEFAULT_SEED = 20261205
STORE_FILENAME = "store.json"
MANIFEST_FILENAME = "manifest.json"
SEQUENCE_FILENAME = "sequence.json"
REPLAY_RESULT_FILENAME = "replay_result.json"
