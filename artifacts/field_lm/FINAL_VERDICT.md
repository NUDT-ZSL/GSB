# 最终判读结论

- 可用于新录音初稿：**是**
- 版本标识：`field-vocab-full-20261212__split-full-12000-seed202__p256__cpu-small__cfg319a9761e7d870a9`
- 新词留出准确率：0.9991（界限 0.60）
- 旧词下降：-0.2042（要求 ≤0.03；负值表示适配后高于基线）
- 参数更新审计：通过
- OOV 一致性：通过（不一致 0，边界改变 0）
- 损失归属：通过（窗口 6148，超差 0，归属错误 0）
- 资源组合：通过；耗时 161.1s，峰值 RSS 703.1 MiB；成立组合：['fast_7min_720mib']
- 稳定性：通过

详细报告：
- `artifacts/field_lm/full-final-pass/acceptance_report.json`
- `artifacts/field_lm/full-final-pass/stability_report.md`
- `artifacts/field_lm/full-final-pass/versions/field-vocab-full-20261212__split-full-12000-seed202__p256__cpu-small__cfg319a9761e7d870a9/manifest.json`
