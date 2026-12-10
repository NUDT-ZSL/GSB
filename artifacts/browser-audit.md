# 浏览器实测审计

- 构建：`2026.12.10-b1-bcd80f5c-c3a457ef`
- 场景：24/24 通过
- 读数访问：448 次，空白 0，值不符 0，不可见块 0
- 转移对象：1792，失效 1792，交还 1792，失效后引用 0
- 重算：0，往返 256

## 场景矩阵

| 场景 | 结论 | 访问 | 空白 | 最大时延 ms | 失效后引用 | 重算 | CLS |
| --- | --- | --- | --- | --- | --- | --- | --- |
| baseline__tablet-weak__tablet__declared | PASS | 12 | 0 | 232.3 | 0 | 0 | 0.000284 |
| baseline__tablet-weak__tablet__reverse | PASS | 13 | 0 | 227.2 | 0 | 0 | 0.000284 |
| baseline__tablet-weak__tablet__interleaved | PASS | 13 | 0 | 227.6 | 0 | 0 | 0.000284 |
| baseline__tablet-weak__large__declared | PASS | 12 | 0 | 235.4 | 0 | 0 | 0.000099 |
| baseline__tablet-weak__large__reverse | PASS | 13 | 0 | 229.8 | 0 | 0 | 0.000099 |
| baseline__tablet-weak__large__interleaved | PASS | 13 | 0 | 228 | 0 | 0 | 0.000099 |
| baseline__normal__tablet__declared | PASS | 12 | 0 | 29.5 | 0 | 0 | 0.000284 |
| baseline__normal__tablet__reverse | PASS | 13 | 0 | 29.9 | 0 | 0 | 0.000284 |
| baseline__normal__tablet__interleaved | PASS | 13 | 0 | 30.1 | 0 | 0 | 0.000284 |
| baseline__normal__large__declared | PASS | 12 | 0 | 32.1 | 0 | 0 | 0.000099 |
| baseline__normal__large__reverse | PASS | 13 | 0 | 30 | 0 | 0 | 0.000099 |
| baseline__normal__large__interleaved | PASS | 13 | 0 | 31.6 | 0 | 0 | 0.000099 |
| scale3__tablet-weak__tablet__declared | PASS | 24 | 0 | 227.8 | 0 | 0 | 0.000935 |
| scale3__tablet-weak__tablet__reverse | PASS | 25 | 0 | 228.3 | 0 | 0 | 0.000935 |
| scale3__tablet-weak__tablet__interleaved | PASS | 25 | 0 | 228 | 0 | 0 | 0.000935 |
| scale3__tablet-weak__large__declared | PASS | 24 | 0 | 228.6 | 0 | 0 | 0.000392 |
| scale3__tablet-weak__large__reverse | PASS | 25 | 0 | 244.4 | 0 | 0 | 0.000392 |
| scale3__tablet-weak__large__interleaved | PASS | 25 | 0 | 233.9 | 0 | 0 | 0.000392 |
| scale3__normal__tablet__declared | PASS | 24 | 0 | 30.1 | 0 | 0 | 0.000935 |
| scale3__normal__tablet__reverse | PASS | 25 | 0 | 29.4 | 0 | 0 | 0.000935 |
| scale3__normal__tablet__interleaved | PASS | 25 | 0 | 30.3 | 0 | 0 | 0.000935 |
| scale3__normal__large__declared | PASS | 24 | 0 | 30.3 | 0 | 0 | 0.000392 |
| scale3__normal__large__reverse | PASS | 25 | 0 | 32.2 | 0 | 0 | 0.000392 |
| scale3__normal__large__interleaved | PASS | 25 | 0 | 32.2 | 0 | 0 | 0.000392 |

## 布局与 CLS

| 运行 | 冷启动 CLS | 二次访问 CLS | 读数块位移 px | 结论 |
| --- | --- | --- | --- | --- |
| layout__baseline__tablet-weak__tablet | 0.000284 | 0.000284 | 0 | PASS |
| layout__baseline__tablet-weak__large | 0.000099 | 0.000099 | 0 | PASS |
| layout__baseline__normal__tablet | 0.000284 | 0.000284 | 0 | PASS |
| layout__baseline__normal__large | 0.000099 | 0.000099 | 0 | PASS |
| layout__scale3__tablet-weak__tablet | 0.000935 | 0.000935 | 0 | PASS |
| layout__scale3__tablet-weak__large | 0.000392 | 0.000392 | 0 | PASS |
| layout__scale3__normal__tablet | 0.000935 | 0.000935 | 0 | PASS |
| layout__scale3__normal__large | 0.000392 | 0.000392 | 0 | PASS |
