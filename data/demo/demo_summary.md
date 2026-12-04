# 档案开放审核内核 —— 端到端演示报告

- 运行环境：Python 3.14.4 / NumPy 2.5.5 / Linux-6.18.58.1-microsoft-standard-WSL2-x86_64-with-glibc2.43
- 工作目录：`data/demo`
- 目录文件：`data/demo/catalog/archive_catalog.txt`（421647 字节，sha256 `e345fbd11e12c89a…`）
- 种子 20261204，记录数 12000；重复生成逐字节相同：**True**

## 1. 目录解析（要求 1）
- 正式目录：合法记录 12000 条，无效 0 条，主题词 12 个；无效原因 {}
- 无效小样例 `data/demo/samples/catalog_invalid_sample.txt`：合法 3，无效 7，原因计数 {'bad_archive_id': 1, 'duplicate_conflict': 2, 'invalid_security': 1, 'missing_archive_id': 1, 'year_out_of_range': 2}
- 无效行裁决明细：第6行(档案号=None)->missing_archive_id; 第7行(档案号=100003)->year_out_of_range; 第9行(档案号=100005)->invalid_security; 第12行(档案号=not-an-id)->bad_archive_id; 第13行(档案号=100007)->year_out_of_range; 第10行(档案号=100006)->duplicate_conflict; 第11行(档案号=100006)->duplicate_conflict
- 词项文档号序列/频次/列表长度完整输出：`data/demo/catalog/term_statistics.json`

## 2. 压缩索引与字节核算（要求 2、3）
- 主题词 12 个，压缩块 867 个，块长 32
- 压缩总字节 28447，原始差值字节 110368，压缩率 25.77%
- 逐块核算表：`data/demo/index/block_accounting.csv`；深度校验码：`OK`

## 3. 查询电池与全量扫描一致性（要求 4、5）

| 查询 | 主题词 | 年份窗口 | 合并 | 命中 | 解压块/总块 | 占比 | 压缩字节 | 跳过块 | 一致 |
|---|---|---|---|---|---|---|---|---|---|
| Q01-经济合同-年份窗口 | 经济,合同 | 2000~2010 | intersect | 53 | 41/145 | 28.28% | 1353 | 104 | 是 |
| Q02-人事-近年公开内部 | 人事 | 2015~2024 | intersect | 477 | 19/71 | 26.76% | 615 | 52 | 是 |
| Q03-基建交通-早年并集 | 基建,交通 | 1990~2005 | union | 926 | 60/145 | 41.38% | 1980 | 85 | 是 |
| Q04-医疗-档案号区间跳跃 | 医疗 | 1985~2024 | intersect | 303 | 19/72 | 26.39% | 627 | 53 | 是 |
| Q05-教育民生司法-三词交集 | 教育,民生,司法 | 2005~2015 | intersect | 9 | 63/213 | 29.58% | 2079 | 150 | 是 |
| Q06-能源财务-全密级并集 | 能源,财务 | 1985~2024 | union | 4362 | 149/149 | 100.00% | 4872 | 0 | 是 |

## 4. 跳块范围手算核对（验收项）
- 共 11 个“查询×主题词”核对项，全部与 `block_accounting.csv` 手算规则一致：**True**
- 明细见 `data/demo/jump_handcheck.md`

## 5. 损坏注入与根因定位演练（要求 5、7）
- 跳跃表 max 篡改：业务码 `E_INDEX`，一致性类别 `jump_range_error`，定位 经济 块 #36（区间 [6200, 6381]），首差文档 `6200`，回退=True，通过=True
- 压缩字节翻转：深度校验码 `E_DECODE`，一致性类别 `decode_error`，定位 医疗 块 #2（区间 [271, 444]），首差文档 `271`，回退=True，通过=True

## 6. 访问账目与统计报告（要求 7、8）
- 访问账目：`data/demo/ledger/access_ledger.jsonl`（JSONL，含块标识/偏移长度/字节/跳过/回退/一致性）
- 查询报告：`data/demo/reports/query_report.md`
- 主题词汇总 CSV：`data/demo/reports/term_summary.csv`

## 7. 复现实验
```bash
python run_demo.py data/demo
python -m pytest tests/ -q
```
