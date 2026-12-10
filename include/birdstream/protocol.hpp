#pragma once

#include <cstdint>
#include <string>
#include <vector>

namespace birdstream {

// 必备参数项（可写入调用中缺一不可）。
extern const std::vector<std::string> kRequiredParams;

// CRC-16/CCITT-FALSE（多项式 0x1021，初值 0xFFFF）。
std::uint16_t crc16Ccitt(const char* data, std::size_t len);

// 按物理分隔符 '|' 切分原始行（转义序列不在此层处理）。
std::vector<std::string> splitRaw(const std::string& line);

// 反转义 payload：\\n \\t \\" \\\\ \\|。非法转义返回 false。
bool unescapePayload(const std::string& raw, std::string& out);

// 严格 UTF-8 校验（拒绝过长编码、代理项、超 0x10FFFF 码点）。
bool isValidUtf8(const char* data, std::size_t len);

// 4 位小写十六进制解析，失败返回 false。
bool parseHex4(const std::string& text, std::uint16_t& value);

// JSON 字符串转义，供审计/清单落盘使用。
std::string jsonEscape(const std::string& text);

// 置信度字段校验：0.00–1.00，两位小数。
bool isValidConfidence(const std::string& text);

}  // namespace birdstream
