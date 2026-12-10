#pragma once

#include <cstddef>
#include <cstdint>
#include <string>
#include <vector>

namespace chessstream {

// CRC32/ISO-HDLC（反射多项式 0xEDB88320，初值/异或输出 0xFFFFFFFF）。
std::uint32_t crc32(const void* data, std::size_t len);
std::uint32_t crc32(const std::string& text);

// 严格 UTF-8 校验：拒绝过长编码、代理项与超过 U+10FFFF 的码点。
bool isValidUtf8(const char* data, std::size_t len);
bool isValidUtf8(const std::string& text);

// 转义感知的字段切分：仅在未被反斜杠转义的 '|' 处切分；
// 被转义的 '|'（\|）与转义序列原样保留给 unescapeField。
std::vector<std::string> splitFields(const std::string& line);

// 反转义字段值：\" \\ \n \t \|。遇到非法转义（含尾部孤立反斜杠）返回 false。
bool unescapeField(const std::string& raw, std::string& out);

// 评估值文法：[+-]? ( 数字(.数字)? | M数字 )，如 +0.32 / -1.05 / M7 / -M3 / 0。
bool isValidEval(const std::string& text);

// 分支标识/父引用标识字符集：字母数字与 _ . -（ROOT 单独判定）。
bool isValidBranchId(const std::string& id);

// 局面标识字符集：字母数字与 _ . - / + :（允许 FEN 风格标识）。
bool isValidPositionId(const std::string& id);

// 8 位小写十六进制解析。
bool parseHex8(const std::string& text, std::uint32_t& value);

// JSON 字符串转义（审计/报告落盘）。
std::string jsonEscape(const std::string& text);

// 把 NodeData 的规范内容拼成 CRC 覆盖串：seq|positionId|move|eval。
std::string canonicalNodeText(std::uint32_t seq, const std::string& positionId,
                               const std::string& move,
                               const std::string& eval);

}  // namespace chessstream
