# 字库资源版本编排验收报告

- 生成时间：2026-12-10T23:38:04.685Z
- 总体结论：通过
- Chromium：Google Chrome for Testing 159.0.8154.6

## 映射与重复发布

| 清单 | 资源 | 代 | 映射 | 重名占用 | 冲突 | 2%上限 | 字段错误 |
| --- | ---: | ---: | ---: | ---: | ---: | --- | ---: |
| scale-40-g2 | 40 | 2 | 40 | 0 | 0 | 是 | 0 |
| scale-40-g12 | 40 | 12 | 40 | 0 | 0 | 是 | 0 |
| matrix-100-g6 | 100 | 6 | 100 | 0 | 0 | 是 | 0 |
| matrix-200-g12 | 200 | 12 | 200 | 0 | 0 | 是 | 0 |
| scale-400-g12 | 400 | 12 | 400 | 0 | 0 | 是 | 0 |
| stress-400-g12 | 400 | 12 | 400 | 0 | 8 | 是 | 0 |
| boundary-empty | 0 | 2 | 0 | 0 | 0 | 是 | 0 |
| boundary-single | 1 | 1 | 1 | 0 | 0 | 是 | 0 |
| boundary-same-digest | 6 | 3 | 6 | 0 | 6 | 否 | 0 |

| 重复清单 | 映射差异 | 结论一致 | ReleaseKey 稳定 |
| --- | ---: | --- | --- |
| scale-40-g12 | 0 | 是 | 是 |
| scale-400-g12 | 0 | 是 | 是 |
| stress-400-g12 | 0 | 是 | 是 |
| boundary-empty | 0 | 是 | 是 |
| boundary-single | 0 | 是 | 是 |
| boundary-same-digest | 0 | 是 | 是 |

## 性能与内存

- 发布耗时比（服务端 totalMs，400/40）：2.088（上限 2.5）
- 发布耗时比（CLI 编排内核，400/40）：2.176（上限 2.5）
- 浏览器步进耗时比（400/40）：1.371（上限 2.5）
- 编排服务峰值 RSS：75.012 MiB（上限 384）
- CLI 发布进程峰值 RSS：40=53.6 MiB，400=64.4 MiB，增幅比=1.201
- 页面渲染进程峰值 RSS：40=213.1 MiB，400=227.3 MiB，增幅比=1.067

## 400 资源 / 12 代跨代核对

- 期望在用 mapped 资源：44；浏览器实际：44
- 逐项错配：0
- 字形卷在用代：G12，18 项
- 码点覆盖清单在用代：G12，13 项
- scale-40-g12：audit.ok=true，混代=0，陈旧=0，错配=0，耗时=44.8 ms，载入=27348 B，渲染峰值=213.1 MiB
- scale-400-g12：audit.ok=true，混代=0，陈旧=0，错配=0，耗时=61.4 ms，载入=126628 B，渲染峰值=227.3 MiB
- stress-400-g12：audit.ok=true，混代=0，陈旧=0，错配=0，耗时=63.5 ms，载入=137164 B，渲染峰值=265.1 MiB

## 自动检查

- ✅ mappingUniqueAllCases
- ✅ artifactHashesVerified
- ✅ conflictCapAllBusinessCases
- ✅ repeatZeroDiff
- ✅ browserWholeGenerationConvergence
- ✅ stressItemZeroMismatch
- ✅ timingRatios
- ✅ memoryLimits
