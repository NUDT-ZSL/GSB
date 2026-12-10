#include "chessstream/protocol.hpp"

#include <cstdio>
#include <cctype>

#include "chessstream/model.hpp"

namespace chessstream {

const char* toString(BranchState state) {
  switch (state) {
    case BranchState::Complete: return "COMPLETE";
    case BranchState::Rejected: return "REJECTED";
    case BranchState::Pending: return "PENDING";
  }
  return "UNKNOWN";
}

const char* toString(RejectReason reason) {
  switch (reason) {
    case RejectReason::None: return "NONE";
    case RejectReason::EmptyBranch: return "EMPTY_BRANCH";
    case RejectReason::BadBranchHeader: return "BAD_BRANCH_HEADER";
    case RejectReason::ParentUnresolved: return "PARENT_UNRESOLVED";
    case RejectReason::BadForkAnchor: return "BAD_FORK_ANCHOR";
    case RejectReason::DuplicateBranch: return "DUPLICATE_BRANCH";
    case RejectReason::BadFieldCount: return "BAD_FIELD_COUNT";
    case RejectReason::BadEscape: return "BAD_ESCAPE";
    case RejectReason::InvalidUtf8: return "INVALID_UTF8";
    case RejectReason::BadEval: return "BAD_EVAL";
    case RejectReason::BadNodeSequence: return "BAD_NODE_SEQUENCE";
    case RejectReason::UnknownFrame: return "UNKNOWN_FRAME";
    case RejectReason::EndCountMismatch: return "END_COUNT_MISMATCH";
    case RejectReason::EndChecksumMismatch: return "END_CHECKSUM_MISMATCH";
    case RejectReason::NodeChecksumMismatch: return "NODE_CHECKSUM_MISMATCH";
    case RejectReason::OrphanEnd: return "ORPHAN_END";
    case RejectReason::OrphanFrame: return "ORPHAN_FRAME";
    case RejectReason::TruncatedMissingEnd: return "TRUNCATED_MISSING_END";
    case RejectReason::BadPositionId: return "BAD_POSITION_ID";
  }
  return "UNKNOWN";
}

const char* reasonCategory(RejectReason reason) {
  switch (reason) {
    case RejectReason::None: return "none";
    case RejectReason::EmptyBranch:
    case RejectReason::BadBranchHeader:
    case RejectReason::BadFieldCount:
    case RejectReason::UnknownFrame:
    case RejectReason::OrphanEnd:
    case RejectReason::OrphanFrame:
      return "structure";
    case RejectReason::BadEscape:
    case RejectReason::InvalidUtf8:
      return "encoding";
    case RejectReason::BadEval:
    case RejectReason::BadNodeSequence:
    case RejectReason::EndCountMismatch:
      return "semantic";
    case RejectReason::BadPositionId:
      return "structure";
    case RejectReason::NodeChecksumMismatch:
    case RejectReason::EndChecksumMismatch:
      return "integrity";
    case RejectReason::ParentUnresolved:
    case RejectReason::BadForkAnchor:
    case RejectReason::DuplicateBranch:
      return "reference";
    case RejectReason::TruncatedMissingEnd:
      return "truncation";
  }
  return "unknown";
}

std::uint32_t crc32(const void* data, std::size_t len) {
  static std::uint32_t table[256];
  static bool initialized = false;
  if (!initialized) {
    for (std::uint32_t i = 0; i < 256; ++i) {
      std::uint32_t value = i;
      for (int bit = 0; bit < 8; ++bit) {
        value = (value & 1U) ? (0xEDB88320U ^ (value >> 1)) : (value >> 1);
      }
      table[i] = value;
    }
    initialized = true;
  }
  std::uint32_t crc = 0xFFFFFFFFU;
  const auto* bytes = static_cast<const unsigned char*>(data);
  for (std::size_t i = 0; i < len; ++i) {
    crc = table[(crc ^ bytes[i]) & 0xFFU] ^ (crc >> 8);
  }
  return crc ^ 0xFFFFFFFFU;
}

std::uint32_t crc32(const std::string& text) {
  return crc32(text.data(), text.size());
}

bool isValidUtf8(const char* data, std::size_t len) {
  const auto* p = reinterpret_cast<const unsigned char*>(data);
  std::size_t i = 0;
  while (i < len) {
    unsigned char b0 = p[i];
    std::uint32_t codepoint = 0;
    int extra = 0;
    if (b0 <= 0x7F) {
      codepoint = b0;
      extra = 0;
    } else if ((b0 & 0xE0) == 0xC0) {
      codepoint = b0 & 0x1F;
      extra = 1;
      if (codepoint < 2) return false;  // 过长编码
    } else if ((b0 & 0xF0) == 0xE0) {
      codepoint = b0 & 0x0F;
      extra = 2;
    } else if ((b0 & 0xF8) == 0xF0) {
      codepoint = b0 & 0x07;
      extra = 3;
      if (codepoint > 4) return false;  // 超过 U+10FFFF
    } else {
      return false;  // 0x80-0xBF 孤立续字节或 0xF8+
    }
    if (i + static_cast<std::size_t>(extra) >= len) return false;
    for (int k = 1; k <= extra; ++k) {
      if ((p[i + k] & 0xC0) != 0x80) return false;
      codepoint = (codepoint << 6) | (p[i + k] & 0x3F);
    }
    if (extra == 2 && codepoint >= 0xD800 && codepoint <= 0xDFFF) {
      return false;  // UTF-16 代理项
    }
    if (extra == 3 && codepoint > 0x10FFFF) return false;
    i += static_cast<std::size_t>(extra) + 1;
  }
  return true;
}

bool isValidUtf8(const std::string& text) {
  return isValidUtf8(text.data(), text.size());
}

std::vector<std::string> splitFields(const std::string& line) {
  std::vector<std::string> fields;
  std::size_t start = 0;
  for (std::size_t i = 0; i < line.size(); ++i) {
    if (line[i] == '\\') {
      ++i;  // 转义对的下一字符不参与分隔判断
      continue;
    }
    if (line[i] == '|') {
      fields.push_back(line.substr(start, i - start));
      start = i + 1;
    }
  }
  fields.push_back(line.substr(start));
  return fields;
}

bool unescapeField(const std::string& raw, std::string& out) {
  out.clear();
  out.reserve(raw.size());
  for (std::size_t i = 0; i < raw.size(); ++i) {
    if (raw[i] != '\\') {
      out.push_back(raw[i]);
      continue;
    }
    if (i + 1 >= raw.size()) return false;  // 尾部孤立反斜杠
    char next = raw[++i];
    switch (next) {
      case '"': out.push_back('"'); break;
      case '\\': out.push_back('\\'); break;
      case 'n': out.push_back('\n'); break;
      case 't': out.push_back('\t'); break;
      case '|': out.push_back('|'); break;
      default: return false;
    }
  }
  return true;
}

bool isValidEval(const std::string& text) {
  if (text.empty() || text.size() > 12) return false;
  std::size_t i = 0;
  if (text[i] == '+' || text[i] == '-') ++i;
  if (i >= text.size()) return false;
  if (text[i] == 'M') {
    ++i;
    if (i >= text.size()) return false;
    for (; i < text.size(); ++i) {
      if (text[i] < '0' || text[i] > '9') return false;
    }
    return true;
  }
  bool digits = false;
  for (; i < text.size(); ++i) {
    if (text[i] >= '0' && text[i] <= '9') {
      digits = true;
    } else if (text[i] == '.') {
      // 只允许一个小数点，且后面至少一位数字
      if (i + 1 >= text.size() || text[i + 1] < '0' ||
          text[i + 1] > '9') {
        return false;
      }
      // 不允许第二个小数点
      for (std::size_t j = i + 1; j < text.size(); ++j) {
        if (text[j] == '.') return false;
      }
    } else {
      return false;
    }
  }
  return digits;
}

bool isValidBranchId(const std::string& id) {
  if (id.empty() || id.size() > 48) return false;
  for (char c : id) {
    unsigned char uc = static_cast<unsigned char>(c);
    bool ok = (c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') ||
              (c >= '0' && c <= '9') || c == '_' || c == '.' || c == '-';
    if (!ok || uc >= 0x80) return false;
  }
  return true;
}

bool isValidPositionId(const std::string& id) {
  if (id.empty() || id.size() > 160) return false;
  for (char c : id) {
    bool ok = (c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') ||
              (c >= '0' && c <= '9') || c == '_' || c == '.' || c == '-' ||
              c == '/' || c == ':' || c == '+';
    if (!ok) return false;
  }
  return true;
}

bool parseHex8(const std::string& text, std::uint32_t& value) {
  if (text.size() != 8) return false;
  value = 0;
  for (char c : text) {
    int digit = -1;
    if (c >= '0' && c <= '9') digit = c - '0';
    else if (c >= 'a' && c <= 'f') digit = c - 'a' + 10;
    else if (c >= 'A' && c <= 'F') digit = c - 'A' + 10;
    else return false;
    value = (value << 4) | static_cast<std::uint32_t>(digit);
  }
  return true;
}

std::string jsonEscape(const std::string& text) {
  std::string out;
  out.reserve(text.size() + 2);
  for (char c : text) {
    switch (c) {
      case '"': out += "\\\""; break;
      case '\\': out += "\\\\"; break;
      case '\n': out += "\\n"; break;
      case '\t': out += "\\t"; break;
      case '\r': out += "\\r"; break;
      default:
        if (static_cast<unsigned char>(c) < 0x20) {
          char buffer[8];
          std::snprintf(buffer, sizeof(buffer), "\\u%04x",
                        static_cast<unsigned char>(c));
          out += buffer;
        } else {
          out.push_back(c);
        }
    }
  }
  return out;
}

std::string canonicalNodeText(std::uint32_t seq, const std::string& positionId,
                               const std::string& move,
                               const std::string& eval) {
  std::string text;
  text.reserve(positionId.size() + move.size() + eval.size() + 16);
  text += std::to_string(seq);
  text.push_back('|');
  text += positionId;
  text.push_back('|');
  text += move;
  text.push_back('|');
  text += eval;
  return text;
}

}  // namespace chessstream
