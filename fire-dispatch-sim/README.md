# 城市消防接警调度推演内核（fdsim）

本地可重复运行的推演内核，仅使用 Python 3 标准库（argparse、json、collections、
zlib、math、random），无需安装第三方包。

## 快速开始

```bash
# 1. 生成固定种子样本（默认种子 20261130，输出逐字节可复现）
python3 main.py generate --out samples

# 2. 执行推演
python3 main.py run --samples samples --policy samples/policy.json --out out
```

## 样本文件（samples/）

- `incidents.json`：接警流水。每条含警情编号、接警/受理完成/调度指令下发/
  站点接收/现场回传建立五个逻辑时刻（整数秒）、警情等级（A/B/C）与辖区。
  样本刻意注入 1 起缺失时刻（J0007）与 1 起倒序时刻（J0013）用于异常识别。
- `topology.json`：链路段依赖拓扑（受理台→调度服务器→无线集群→车载终端→
  图传通道）及四个分段（受理/调度下发/站点接收/现场回传建立）到链路的映射
  与各段容量参考值。
- `health.json`：各链路段逐逻辑时刻（60 秒/步，400 步）整型健康采样 0..100，
  含无线集群、图传通道的注入劣化区间。
- `policy.json`：策略声明。各等级时效上限、健康阈值与滑动窗口、降级系数、
  分流比例、各段容量上界、备用通道能力、触发阈值及 adjustment 调整声明
  （生效时间窗 + 新时效上限/降级系数，用于增量重算）。

## 输出文件（out/）

- `flow_model.json`：统一流转模型（按警情编号索引）与结构化异常清单
  （missing_field / out_of_order），异常警情不参与时效核算。
- `timing.json`：逐警情四段耗时、总时长、达标状态与超标秒数；各等级达标率；
  超标警情停滞段定位；按段分组的时间占比账目。
- `health.json`：各链路滑动窗口聚合值与劣化区间（起止、最低/平均健康度）。
- `attribution.json`：逐超标警情的瓶颈段归因排序（重叠时长×劣化程度加权），
  主因段必为存在实际劣化区间的段，无重叠劣化时主因为 null。
- `simulation.json`：各段可用能力（槽位）统计、待办积压与待办积分、
  守恒校验（backlog_end − backlog_start == arrivals − processed）、
  未完成警情清单及三种动作（维持/分流/降级）的仿真结果。
- `recommendations.json`：动作建议排序（达标提升降序、资源代价升序），
  每条含触发条件、预期达标率与代价（占用备用通道数 / 降级影响警情数）。
- `incremental.json`：策略调整后的增量重算结果（仅受影响警情与相关健康
  窗口）及与全量重算逐警情逐段比对的差异报告。

## 仿真模型

整数逻辑步（步长 = health.period）。分段 s 在步 k 的并发槽位
`slots = capacity[s] × min(该段链路健康值) // 100`；每起警情服务需求为实测段
耗时，在役每步推进一个步长，槽位仅限制新开工（非抢占）。分流将劣化最重分段
的部分警情（按警情编号 CRC32 确定性选取，比例 = divert_ratio）导向备用通道
（槽位 = backup_capacity，健康视为 100）；降级将图传段服务时间乘以
degrade_factor（向上取整）。模拟前后总到达量一致，积压变化 = 到达 − 处理。

## 错误码（非零退出码 2，结构化 JSON 输出到 stderr）

- `E_SAMPLE_MISSING` 样本文件缺失；`E_JSON_PARSE` JSON 解析失败
- `E_DUP_ID` 警情编号重复；`E_NEG_TIME` 时刻为负；`E_SCHEMA` 记录结构非法
- `E_TOPOLOGY` 拓扑声明非法；`E_HEALTH` 健康采样非法
- `E_POLICY_FIELD` 策略缺少必填字段或取值非法；`E_POLICY_LEVEL` 等级无时效上限
