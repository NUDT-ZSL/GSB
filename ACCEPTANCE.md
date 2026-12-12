# 验收映射与复现命令

## 一键复现

```bash
cd /home/liang/feedback/uid42a8691e-default-1470
PYTHON=/home/liang/.feedback/python-base/bin/python \
DATA_DIR=data/field_cue_full \
OUTPUT_DIR=artifacts/field_lm/full \
./scripts/run_acceptance.sh
```

脚本会生成 full 夹具、运行 `acceptance`（canonical + stability + 版本发布）并执行 pytest。

## 手工分阶段

```bash
PY=/home/liang/.feedback/python-base/bin/python

$PY main.py generate --data-dir data/field_cue_full --scale full

MALLOC_ARENA_MAX=2 OMP_NUM_THREADS=4 \
/usr/bin/time -f 'TIME=%e RSS_KB=%M' \
$PY main.py run \
  --data-dir data/field_cue_full \
  --output-dir artifacts/field_lm/full \
  --publish

$PY main.py stability \
  --data-dir data/field_cue_full \
  --output-dir artifacts/field_lm/full

$PY -m pytest tests -q
```

## 判定顺序

`run_report.json -> verdict.usable` 只有在以下条件同时成立时为 true：

- 新词准确率 ≥ 0.60；
- 旧词下降 ≤ 0.03；
- 新词/旧词参数更新审计通过；
- OOV 丢弃率与一致性通过；
- 窗口损失归属零超差、零归属错误；
- 至少一个资源时间/内存组合成立。

`acceptance_report.json` 还会合并 `stability_report.json` 的顺序/打包稳定性结果，并在全部通过后发布唯一版本。

## 回退

```python
from field_lm.versioning import VersionRegistry
registry = VersionRegistry("artifacts/field_lm/full/versions")
registry.rollback("<identity_key>")
print(registry.current_manifest())
```

同一 `vocab_version + split_id + pack_length + param_tier + config_hash` 只能对应一份权重；重复发布相同 SHA 幂等，不同 SHA 会抛出 `VersionConflictError`。
