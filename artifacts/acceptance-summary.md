# 漫画合稿台验收报告

生成时间：2026-12-11T05:51:22.685Z
总判定：ALL CHECKS PASSED（33/33）

## 关键实测
- 常规首屏 ready：581 ms；FCP：428 ms
- 脚本+样式文件：37.52 KiB；ResourceTiming 传输：38.11 KiB
- 受限首屏 ready：1298 ms；参考图全加载：是
- 安全事件：常规外连 0、脚本传感器 0、CSP 0、页面错误 0
- 内存：300=257.3 MiB，600=356.2 MiB，倍率=1.38

## 检查项
- PASS 前端源码与入口零危险 DOM 汇入口
- PASS 常规首屏脚本与样式 ≤ 900 KiB
- PASS 当前字节组合满足 ≤ 700 KiB 严格档（触发 P95≤150ms）
- PASS Node 性能基准全部阈值通过
- PASS 600/300 处理 P95 倍率 ≤ 2.0
- PASS 常规首屏可读 ≤ 2.2s
- PASS 常规首屏脚本与样式传输字节 ≤ 900 KiB
- PASS corpus-base-300 浏览器合并呈现完成 < 500ms
- PASS corpus-base-300 计数/类目/覆盖/呈现满足契约
- PASS stress-300 浏览器合并呈现完成 < 500ms
- PASS stress-300 计数/类目/覆盖/呈现满足契约
- PASS stress-600 浏览器合并呈现完成 < 500ms
- PASS stress-600 计数/类目/覆盖/呈现满足契约
- PASS corpus-ext-600 浏览器合并呈现完成 < 500ms
- PASS corpus-ext-600 计数/类目/覆盖/呈现满足契约
- PASS equiv-triples 浏览器合并呈现完成 < 500ms
- PASS equiv-triples 计数/类目/覆盖/呈现满足契约
- PASS 基准页面 DOM 计数为 300/228/72/13
- PASS 基准浏览器呈现文字与参考落点零不一致
- PASS 合法着重号以 CSS dot 呈现且箭头/参考图存在
- PASS 乱序后类目归并与逐条结论不变
- PASS 渲染卡片与类目区无脚本节点或内联事件属性
- PASS 常规真实浏览器零授权外连接
- PASS 常规真实浏览器零片段脚本执行事件
- PASS 常规零 CSP/页面错误/弹窗
- PASS 受限网络首屏可读 ≤ 4.5s
- PASS 受限网络零授权外连接
- PASS 受限网络零脚本执行/CSP/页面错误
- PASS 受限网络仍完整呈现采信样式与参考图
- PASS 300 档页面渲染进程峰值内存 ≤ 640 MiB
- PASS 600 档页面渲染进程峰值内存 < 768 MiB
- PASS 600/300 渲染进程峰值内存比 ≤ 1.5
- PASS 类目上限在 300/600 两档成立
