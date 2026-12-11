#include "ldf/adjudicator.hpp"

#include <cctype>
#include <cstdio>

namespace ldf {

std::vector<std::string> split_tab(std::string_view line) {
  std::vector<std::string> fields;
  std::size_t begin = 0;
  while (true) {
    const std::size_t tab = line.find('\t', begin);
    if (tab == std::string_view::npos) {
      fields.emplace_back(line.substr(begin));
      break;
    }
    fields.emplace_back(line.substr(begin, tab - begin));
    begin = tab + 1;
  }
  return fields;
}

std::string split_tsv_field(const std::vector<std::string>& fields, std::size_t index,
                            const std::string& separator) {
  if (index >= fields.size()) return {};
  if (index + 1 == fields.size()) return fields[index];
  std::string value = fields[index];
  for (std::size_t i = index + 1; i < fields.size(); ++i) {
    value += separator;
    value += fields[i];
  }
  return value;
}

namespace {

void append_utf8(std::string& out, char32_t codepoint) {
  if (codepoint <= 0x7F) {
    out.push_back(static_cast<char>(codepoint));
  } else if (codepoint <= 0x7FF) {
    out.push_back(static_cast<char>(0xC0 | (codepoint >> 6)));
    out.push_back(static_cast<char>(0x80 | (codepoint & 0x3F)));
  } else if (codepoint <= 0xFFFF) {
    out.push_back(static_cast<char>(0xE0 | (codepoint >> 12)));
    out.push_back(static_cast<char>(0x80 | ((codepoint >> 6) & 0x3F)));
    out.push_back(static_cast<char>(0x80 | (codepoint & 0x3F)));
  } else {
    out.push_back(static_cast<char>(0xF0 | (codepoint >> 18)));
    out.push_back(static_cast<char>(0x80 | ((codepoint >> 12) & 0x3F)));
    out.push_back(static_cast<char>(0x80 | ((codepoint >> 6) & 0x3F)));
    out.push_back(static_cast<char>(0x80 | (codepoint & 0x3F)));
  }
}

int hex_value(char c) {
  if (c >= '0' && c <= '9') return c - '0';
  if (c >= 'a' && c <= 'f') return c - 'a' + 10;
  if (c >= 'A' && c <= 'F') return c - 'A' + 10;
  return -1;
}

bool parse_u_hex(std::string_view raw, std::size_t pos, char32_t& value) {
  if (pos + 4 > raw.size()) return false;
  char32_t result = 0;
  for (std::size_t i = 0; i < 4; ++i) {
    const int digit = hex_value(raw[pos + i]);
    if (digit < 0) return false;
    result = static_cast<char32_t>((result << 4) | static_cast<unsigned>(digit));
  }
  value = result;
  return true;
}

}  // namespace

std::string decode_json_string_literal(std::string_view raw) {
  if (raw.size() < 2 || raw.front() != '"') return std::string(raw);

  std::string decoded;
  decoded.reserve(raw.size());
  std::size_t i = 1;
  while (i < raw.size()) {
    const char c = raw[i];
    if (c == '"') break;
    if (c != '\\' || i + 1 >= raw.size()) {
      decoded.push_back(c);
      ++i;
      continue;
    }

    const char escape = raw[i + 1];
    i += 2;
    switch (escape) {
      case '"': decoded.push_back('"'); break;
      case '\\': decoded.push_back('\\'); break;
      case '/': decoded.push_back('/'); break;
      case 'b': decoded.push_back('\b'); break;
      case 'f': decoded.push_back('\f'); break;
      case 'n': decoded.push_back('\n'); break;
      case 'r': decoded.push_back('\r'); break;
      case 't': decoded.push_back('\t'); break;
      case 'u': {
        char32_t codepoint = 0;
        if (!parse_u_hex(raw, i, codepoint)) {
          decoded.append("\\u");
          continue;
        }
        i += 4;
        if (codepoint >= 0xD800 && codepoint <= 0xDBFF && i + 6 <= raw.size() &&
            raw[i] == '\\' && raw[i + 1] == 'u') {
          char32_t low = 0;
          if (parse_u_hex(raw, i + 2, low) && low >= 0xDC00 && low <= 0xDFFF) {
            codepoint = 0x10000 + ((codepoint - 0xD800) << 10) + (low - 0xDC00);
            i += 6;
          }
        }
        append_utf8(decoded, codepoint);
        break;
      }
      default:
        decoded.push_back(escape);
        break;
    }
  }
  return decoded;
}

bool looks_like_truncated_json_escape(std::string_view value) {
  if (value.empty()) return false;
  const std::size_t last_backslash = value.rfind('\\');
  if (last_backslash == std::string_view::npos) return false;
  if (last_backslash == value.size() - 1) return true;
  if (value[last_backslash + 1] != 'u') return false;
  const std::size_t digits = value.size() - (last_backslash + 2);
  if (digits > 4) return false;
  for (std::size_t i = last_backslash + 2; i < value.size(); ++i) {
    if (hex_value(value[i]) < 0) return false;
  }
  return true;
}

}  // namespace ldf
