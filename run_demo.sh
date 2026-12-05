#!/usr/bin/env bash
# 本机端到端演练：生成样例 → 五场景归因 → 复算比对 → 历史回查。
# 不访问任何外部集群或真实训练服务。
set -euo pipefail

STORE="${STORE:-runs}"
SEED="${SEED:-20261206}"
SCENARIOS=(baseline compute_tail comm_spike quota_boundary contradiction)

python3 tools/generate_samples.py --output-dir samples --seed "${SEED}"

for scenario in "${SCENARIOS[@]}"; do
  echo "== 归因批次 batch-${scenario} =="
  python3 -m attribution run \
    --store "${STORE}" \
    --events "samples/${scenario}/events.jsonl" \
    --quotas "samples/${scenario}/quotas.jsonl" \
    --specs "samples/${scenario}/device_specs.jsonl" \
    --batch-id "batch-${scenario}" >/dev/null
done

echo "== 同一事件流两次运行复算比对 =="
python3 -m attribution replay \
  --store "${STORE}" \
  --events samples/comm_spike/events.jsonl \
  --quotas samples/comm_spike/quotas.jsonl \
  --specs samples/comm_spike/device_specs.jsonl \
  --batch-id batch-comm_spike \
  --save >/tmp/attribution_replay.json
python3 -c "import json; d=json.load(open('/tmp/attribution_replay.json')); print('identical=', d['identical'], 'differences=', d['difference_count'])"

echo "== 历史批次索引 =="
python3 -m attribution history --store "${STORE}"
