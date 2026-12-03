# 交付物入口：职业转型学习路径内核

本仓库根目录的 `README.md` 是任务题面；实现位于新建项目目录
[`career_path_kernel/`](career_path_kernel/README.md)（Python 3.10+，NumPy + 标准库 sqlite3，全离线）。

最快验收（约 5 秒，38 项测试 + 基准产物 + 退出码核对）：

```bash
cd career_path_kernel
bash run_acceptance.sh
```

常用命令：

```bash
python3 -m careerpath analyze                      # v1 样本 + 演示学员 + 数据分析师，完整中文报告
python3 -m careerpath analyze --format json --out artifacts/analysis_v1.json
python3 -m careerpath compare --old samples/v1 --new samples/v2   # 版本对比与边变化归因
python3 -m careerpath demo --script samples/student/demo_session.txt
python3 -m unittest discover -s tests -v
```

关键基准结论：v1 路径 `S_SQL → S_PANDAS → S_VIZ → S_CSS → S_JS → S_DASH → S_STAT → S_LLM`；
`S_ML` 因前置 `S_MATH` 不在任何职位要求中且学员未掌握而被报告为阻塞缺口；
`S_LLM` 置信度 0.4889 触发人工复核；v2 新增 `S_DATA_STORY`、退出 `S_CSS/S_JS/S_STAT/S_LLM`，
每处变化均归因到具体依赖边/需求边。异常输入返回退出码 2/3/4 与业务错误码
`E_UNKNOWN_JOB / E_UNKNOWN_SKILL / E_CYCLE_UNBREAKABLE`。

完整规则、公式、样本设计与测试映射见 `career_path_kernel/README.md`；
可直接查阅的基准输出在 `career_path_kernel/artifacts/`。
