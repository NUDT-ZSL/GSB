#!/usr/bin/env bash
# 端到端验收脚本：单元测试 -> 参数校验 -> 样本生成/真值核对 -> 全量推演 ->
# 越限保护 -> 参数修订局部/全量比对 -> 崩溃续算一致性 -> 验收报告。
# 仅需 Linux + Python 3 标准库。用法: bash run_acceptance.sh
set -euo pipefail

cd "$(dirname "$0")"
PY="${PYTHON:-python3}"
SEED=20261206
SAMPLE="samples/seed_${SEED}"
mkdir -p evidence records

echo "== [1/9] 单元测试（含手工定点真值、裁决、闭包、续算、生成器） =="
"$PY" -m unittest discover -s tests -v 2>&1 | tee evidence/unittest.log
grep -q "^OK" evidence/unittest.log

echo "== [2/9] 校验内置参数 params/（应 0 错误） =="
"$PY" -m prosthetic_train.cli validate --config params --json-out evidence/validation_canonical.json \
    > evidence/validate_canonical.log
grep -q "校验结论: 通过" evidence/validate_canonical.log

echo "== [3/9] 校验非法参数夹具（应检出缺陷并以退出码 2 拒绝） =="
set +e
"$PY" -m prosthetic_train.cli validate --config tests/fixtures/invalid_config \
    > evidence/validate_invalid.log 2>&1
INVALID_RC=$?
set -e
if [ "$INVALID_RC" -ne 2 ]; then
  echo "非法夹具预期退出码 2，实际 $INVALID_RC"; cat evidence/validate_invalid.log; exit 1
fi
grep -q "joint_hierarchy_cycle" evidence/validate_invalid.log
grep -q "priority_duplicate" evidence/validate_invalid.log
echo "  非法参数清单已写入 evidence/validate_invalid.log（退出码 $INVALID_RC）"

echo "== [4/9] 内置 params 全量推演并导出账目 =="
"$PY" -m prosthetic_train.cli run --config params --output records/canonical/record.json \
    > evidence/run_canonical.log
"$PY" -m prosthetic_train.cli report --record records/canonical/record.json \
    --out evidence/report_canonical.txt > evidence/report_canonical.stdout.log

echo "== [5/9] 固定种子生成确定性样本 + 独立真值核对 =="
"$PY" generate_sample.py --seed "$SEED" --out "$SAMPLE" \
    > evidence/generate_sample.log
"$PY" -m prosthetic_train.cli run --config "$SAMPLE" --output records/sample/record.json \
    > evidence/run_sample.log
"$PY" -m prosthetic_train.cli verify-truth --config "$SAMPLE" --truth "$SAMPLE/truth.json" \
    --record records/sample/record.json --out evidence/verify_truth.json \
    | tee evidence/verify_truth.log
grep -q "结论: PASS" evidence/verify_truth.log

echo "== [6/9] 修订膝关节力矩上限，闭包局部重算 vs 全量重算 =="
"$PY" -m prosthetic_train.cli revise --config "$SAMPLE" --joint knee --limit-fp 48000 \
    --baseline records/sample/record.json --out-dir records/revise_sample \
    | tee evidence/revise.log
grep -q "consistent=True diffs=0" evidence/revise.log

echo "== [6b/9] 修订踝关节力矩上限（更保守适配），验证踝依赖闭包 =="
"$PY" -m prosthetic_train.cli revise --config "$SAMPLE" --joint ankle --limit-fp 22000 \
    --baseline records/sample/record.json --out-dir records/revise_ankle \
    | tee evidence/revise_ankle.log
grep -q "consistent=True diffs=0" evidence/revise_ankle.log
grep -q "受影响动作 \['a_ankle_march', 'a_ankle_push'\]" evidence/revise_ankle.log

echo "== [7/9] 崩溃模拟（t=9 后退出码 42） -> 检查点续算 =="
set +e
"$PY" -m prosthetic_train.cli run --config params --output records/resume/record.json \
    --simulate-crash-after 9 > evidence/crash.log 2>&1
CRASH_RC=$?
set -e
if [ "$CRASH_RC" -ne 42 ]; then
  echo "崩溃模拟预期退出码 42，实际 $CRASH_RC"; cat evidence/crash.log; exit 1
fi
"$PY" -m prosthetic_train.cli run --config params --output records/resume/record.json --resume \
    > evidence/resume.log
"$PY" -m prosthetic_train.cli compare --a records/resume/record.json --b records/canonical/record.json \
    --out evidence/resume_compare.json | tee evidence/resume_compare.log
grep -q "结论: 一致" evidence/resume_compare.log

echo "== [8/9] 生成器重复生成确定性（同种子两次产物哈希比对） =="
"$PY" - <<'PY'
import hashlib, os, subprocess, sys, tempfile
root = os.getcwd()
with tempfile.TemporaryDirectory() as tmp:
    d1, d2 = os.path.join(tmp, "a"), os.path.join(tmp, "b")
    for d in (d1, d2):
        subprocess.run([sys.executable, "generate_sample.py", "--seed", "20261206", "--out", d],
                       check=True, cwd=root, capture_output=True)
    names = ["joints.json", "actions.json", "rules.json", "truth.json", "manifest.json"]
    for name in names:
        h1 = hashlib.sha256(open(os.path.join(d1, name), "rb").read()).hexdigest()
        h2 = hashlib.sha256(open(os.path.join(d2, name), "rb").read()).hexdigest()
        assert h1 == h2, name
    print("DETERMINISTIC OK: 同种子两次生成的 5 个文件 sha256 完全一致")
PY

echo "== [9/9] 验收核对器汇总并生成报告 =="
"$PY" scripts/acceptance_checks.py | tee evidence/acceptance_checks.log

echo
echo "全部验收步骤完成。报告: evidence/ACCEPTANCE_REPORT.md"
