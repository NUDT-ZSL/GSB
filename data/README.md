# 本地确定性数据

`samples/train` 与 `samples/validation` 由
`python3 tools/generate_fixtures.py` 以固定种子 `20261202` 生成。

每个有效样本包含：

- `sample_id`：样本编号；
- `length`：步骤数；
- `steps[].step_id`：正数步骤编号；
- `steps[].text`：设备操作说明步骤文本；
- `steps[].omission_label`：该步骤是否被跳漏的 0/1 标签。

两个目录中的 `rejected-*` 文件分别演示标签缺失和步骤编号非正，载入时会
被剔除并触发 `E_SAMPLE`，不会进入训练或验证。
