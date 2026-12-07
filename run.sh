#!/usr/bin/env bash
# 本机离线启动入口：读入 data/ 下同一组输入，重跑结果到 out/
set -euo pipefail

cd "$(dirname "$0")"

python3 -m manuscript_lemma run \
  --manuscript data/manuscript.txt \
  --versions data/versions.tsv \
  --variants data/variants.tsv \
  --rules data/rules.tsv \
  --samples data/samples.tsv \
  --out "${1:-out}"
