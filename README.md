污水处理厂的排放监控数据需要以 HTTP 接口提供给监管平台，客户端按监测点编号与时间段请求监测记录，并支持对大文件分段下载以便断点续传。客户端会声明 Accept 与 Accept-Encoding 偏好，用 Range 请求获取导出文件的字节区间，用 If-Range 携带 ETag 或 Last-Modified 做条件校验。服务端需要从一份确定性生成的监测数据集与文件清单出发，按照 HTTP 内容协商与范围请求的规则给出正确的响应表示、状态码与头部，避免因编码或类型不匹配导致解析失败，并保证范围字节的准确性。

任务环境与准备：
准备 Linux（WSL Ubuntu）上的 Python 3 运行环境，仅使用标准库，无需安装第三方包或配置外部服务。
在工作区创建项目目录，运行确定性数据生成器按固定种子写出监测数据文件与文件清单，作为后续协商与范围响应的真值来源。
通过标准库 http.server 与 socketserver 在本机回环地址启动 HTTP 服务，并使用仓库内测试客户端脚本发起请求完成校验。

业务要求：
1. 实现 Accept 与 Accept-Encoding 头部解析与协商：按 q 值（含 q=0 排除）、通配符 */* 与 *、显式媒体类型优先级以及 Accept-Encoding 中 identity 与 gzip 的取舍，从服务端支持的 application/json 与 text/csv 类型及 identity、gzip 编码中选出单一最匹配的响应表示，并输出协商依据（候选 q 值、通配符命中、最终排序与选择理由）。
2. 根据协商结果生成响应表示：对 JSON 与 CSV 两种格式做正确的字段转义（CSV 需处理逗号、双引号、换行与缺失值），在启用 gzip 时输出压缩后的完整字节流，并保证 Content-Type、Content-Encoding、Content-Length 与 ETag 彼此一致且 ETag 基于表示内容与编码计算。
3. 解析 Range 头部中的单区间字节请求，支持 bytes=start-end、bytes=start- 与 bytes=-suffix 三种形式，对可满足区间返回 206 状态码、Content-Range: bytes start-end/length 以及对应字节内容，且返回字节段必须与未压缩表示对应区间逐字节一致。
4. 对不可满足或语法非法的 Range 请求返回 416 状态码，携带 Content-Range: bytes */length 标明当前资源总长度，并在响应体中给出结构化错误说明；对多区间或非 bytes 单位的 Range 按不支持处理并返回 416。
5. 实现 If-Range 条件范围请求：解析 If-Range 中的强 ETag 或 HTTP-date，与当前表示 ETag 做强比较或与 Last-Modified 做时间比较，相等时返回对应范围内容（206），不相等或格式非法时忽略 Range 返回完整 200 表示。
6. 当 Accept 头部无法匹配任何可用表示（例如仅接受 application/xml 或所有候选 q=0）时返回 406 状态码，并在响应中列出服务端实际支持的媒体类型与编码组合及其 q 值来源，同时生成对应 ETag。
7. 提供确定性监测数据生成器与文件清单：按固定种子生成若干监测点的时间序列（含 COD、氨氮、pH、流量字段及部分缺失值）并写出数据文件与清单，清单记录每个文件的版本、长度、ETag 与 Last-Modified，作为协商与范围响应唯一真值来源。
8. 实现本地 HTTP 测试客户端与结果校验：构造携带不同 Accept、Accept-Encoding、Range 与 If-Range 的请求，记录服务端状态码与响应头部，逐项对照手工计算的协商结果、字节区间内容、416 长度与 406 类型列表，输出可重复的校验报告。

验收：
启动本地服务后按客户端请求核对协商选择、206 字节区间与 Content-Range、416 总长度、If-Range 分支以及 406 类型列表，均与手工计算和原始文件一致。
