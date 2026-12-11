# 园林种植设计工作台 · 真实浏览器验收报告

生成时间：2026-12-11T00:35:22.362Z
重复次数/单元：11；规模：base, triple；视口：tablet, desk

**总判定：ALL CHECKS PASSED**（120/120）

## 首屏可读时延与预算
| 单元 | 重复 | p95(ms) | 最长(ms) | 字节(KiB,max) | 请求(max) | 图标字体(max) | CLS | 可读 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| base/tablet/normal | 11 | 159 | 159 | 18.55 | 6 | 4 | 0.0066 | 是 |
| base/tablet/restricted | 11 | 962 | 962 | 18.55 | 6 | 4 | 0.0066 | 是 |
| base/desk/normal | 11 | 153 | 153 | 18.55 | 6 | 4 | 0.002 | 是 |
| base/desk/restricted | 11 | 1004 | 1004 | 18.55 | 6 | 4 | 0.002 | 是 |
| triple/tablet/normal | 11 | 179 | 179 | 18.55 | 6 | 4 | 0.0067 | 是 |
| triple/tablet/restricted | 11 | 1036 | 1036 | 18.55 | 6 | 4 | 0.0067 | 是 |
| triple/desk/normal | 11 | 251 | 251 | 18.55 | 6 | 4 | 0.002 | 是 |
| triple/desk/restricted | 11 | 1010 | 1010 | 18.55 | 6 | 4 | 0.002 | 是 |

## 拖动缩放巡回
| 单元 | 操作数 | p95(ms) | 最长(ms) | 停顿数/占比 | CLS | 位移注记 | 内容错配 | 重复图标 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| base/tablet/normal | 56 | 293 | 326 | 0/0.0% | 0.0067 | 0/421 | 0 | 0 |
| base/desk/normal | 56 | 353 | 1272 | 1/1.8% | 0.002 | 0/421 | 0 | 0 |
| triple/tablet/normal | 168 | 333 | 1229 | 2/1.2% | 0.0067 | 0/1263 | 0 | 0 |
| triple/desk/normal | 168 | 492 | 1445 | 3/1.8% | 0.002 | 0/1263 | 0 | 0 |

## 三倍增长与内存
- tablet/restrictedP95Ratio: 1.08×
- desk/restrictedP95Ratio: 1.01×
- base: 页面渲染进程峰值 RSS 259.6 MiB（上限 448）
- triple: 页面渲染进程峰值 RSS 398 MiB（上限 448）

## 失败项
- 无
