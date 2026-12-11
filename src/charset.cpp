#include "gsb/charset.h"

#include <iconv.h>

#include <cerrno>
#include <cstdint>
#include <cstring>
#include <limits>
#include <string>

namespace gsb {
namespace {

bool isAscii(std::string_view bytes) {
  for (unsigned char c : bytes) {
    if (c >= 0x80) {
      return false;
    }
  }
  return true;
}

void markBroken(std::size_t offset, std::size_t size, std::size_t* bad_offset,
                bool* truncated) {
  if (bad_offset != nullptr) {
    *bad_offset = offset;
  }
  if (truncated != nullptr) {
    *truncated = offset >= size;
  }
}

std::string decodeWithIconv(std::string_view bytes, const char* from,
                            bool* ok) {
  *ok = false;
  iconv_t cd = iconv_open("UTF-8", from);
  if (cd == reinterpret_cast<iconv_t>(-1)) {
    return {};
  }

  std::string output;
  output.resize(bytes.size() * 4 + 16);
  char* in_ptr = const_cast<char*>(bytes.data());
  std::size_t in_left = bytes.size();
  char* out_ptr = output.data();
  std::size_t out_left = output.size();

  while (in_left != 0) {
    std::size_t rc = iconv(cd, &in_ptr, &in_left, &out_ptr, &out_left);
    if (rc == static_cast<std::size_t>(-1)) {
      if (errno == E2BIG) {
        std::size_t used = output.size() - out_left;
        output.resize(output.size() * 2 + 16);
        out_ptr = output.data() + used;
        out_left = output.size() - used;
        continue;
      }
      iconv_close(cd);
      return {};
    }
  }
  iconv_close(cd);
  output.resize(output.size() - out_left);
  *ok = true;
  return output;
}

std::size_t segmentStartForEntity(std::string_view raw, std::size_t start) {
  std::size_t end = raw.find('&', start);
  if (end == std::string_view::npos) {
    end = raw.size();
  }
  return end;
}

bool appendEntity(std::string_view raw, std::size_t* pos, std::string* out) {
  const std::size_t end = raw.find(';', *pos + 1);
  if (end == std::string_view::npos) {
    return false;
  }
  const std::string_view name = raw.substr(*pos + 1, end - *pos - 1);
  if (name == "amp") {
    out->push_back('&');
  } else if (name == "lt") {
    out->push_back('<');
  } else if (name == "gt") {
    out->push_back('>');
  } else if (name == "quot") {
    out->push_back('"');
  } else if (name == "apos") {
    out->push_back('\'');
  } else if (!name.empty() && name.front() == '#') {
    std::uint32_t cp = 0;
    bool valid = true;
    std::size_t i = 1;
    int base = 10;
    if (i < name.size() && (name[i] == 'x' || name[i] == 'X')) {
      base = 16;
      ++i;
    }
    if (i == name.size()) {
      valid = false;
    }
    for (; valid && i < name.size(); ++i) {
      unsigned char c = static_cast<unsigned char>(name[i]);
      int digit = -1;
      if (c >= '0' && c <= '9') {
        digit = c - '0';
      } else if (base == 16 && c >= 'a' && c <= 'f') {
        digit = c - 'a' + 10;
      } else if (base == 16 && c >= 'A' && c <= 'F') {
        digit = c - 'A' + 10;
      } else {
        valid = false;
      }
      if (valid) {
        cp = cp * static_cast<std::uint32_t>(base) +
             static_cast<std::uint32_t>(digit);
        if (cp > 0x10FFFF) {
          valid = false;
        }
      }
    }
    if (!valid || (cp >= 0xD800 && cp <= 0xDFFF)) {
      return false;
    }
    if (cp <= 0x7F) {
      out->push_back(static_cast<char>(cp));
    } else if (cp <= 0x7FF) {
      out->push_back(static_cast<char>(0xC0 | (cp >> 6)));
      out->push_back(static_cast<char>(0x80 | (cp & 0x3F)));
    } else if (cp <= 0xFFFF) {
      out->push_back(static_cast<char>(0xE0 | (cp >> 12)));
      out->push_back(static_cast<char>(0x80 | ((cp >> 6) & 0x3F)));
      out->push_back(static_cast<char>(0x80 | (cp & 0x3F)));
    } else {
      out->push_back(static_cast<char>(0xF0 | (cp >> 18)));
      out->push_back(static_cast<char>(0x80 | ((cp >> 12) & 0x3F)));
      out->push_back(static_cast<char>(0x80 | ((cp >> 6) & 0x3F)));
      out->push_back(static_cast<char>(0x80 | (cp & 0x3F)));
    }
  } else {
    return false;
  }
  *pos = end + 1;
  return true;
}

}  // namespace

bool isValidUtf8(std::string_view bytes, std::size_t* bad_offset,
                 bool* truncated) noexcept {
  const auto* s = reinterpret_cast<const unsigned char*>(bytes.data());
  const std::size_t n = bytes.size();
  std::size_t i = 0;
  while (i < n) {
    const unsigned char b0 = s[i];
    if (b0 < 0x80) {
      ++i;
      continue;
    }

    std::size_t need = 0;
    unsigned char lo = 0x80;
    unsigned char hi = 0xBF;
    if (b0 >= 0xC2 && b0 <= 0xDF) {
      need = 1;
    } else if (b0 == 0xE0) {
      need = 2;
      lo = 0xA0;
    } else if (b0 >= 0xE1 && b0 <= 0xEC) {
      need = 2;
    } else if (b0 == 0xED) {
      need = 2;
      hi = 0x9F;
    } else if (b0 >= 0xEE && b0 <= 0xEF) {
      need = 2;
    } else if (b0 == 0xF0) {
      need = 3;
      lo = 0x90;
    } else if (b0 >= 0xF1 && b0 <= 0xF3) {
      need = 3;
    } else if (b0 == 0xF4) {
      need = 3;
      hi = 0x8F;
    } else {
      markBroken(i, n, bad_offset, truncated);
      return false;
    }

    if (i + need >= n) {
      markBroken(i, n, bad_offset, truncated);
      return false;
    }
    const unsigned char b1 = s[i + 1];
    if (b1 < lo || b1 > hi) {
      markBroken(i + 1, n, bad_offset, truncated);
      return false;
    }
    for (std::size_t j = 2; j <= need; ++j) {
      const unsigned char b = s[i + j];
      if (b < 0x80 || b > 0xBF) {
        markBroken(i + j, n, bad_offset, truncated);
        return false;
      }
    }
    i += need + 1;
  }
  return true;
}

bool isValidGb18030(std::string_view bytes, std::size_t* bad_offset,
                    bool* truncated) noexcept {
  const auto* s = reinterpret_cast<const unsigned char*>(bytes.data());
  const std::size_t n = bytes.size();
  std::size_t i = 0;
  while (i < n) {
    const unsigned char b0 = s[i];
    if (b0 < 0x80 || b0 == 0x80) {
      ++i;
      continue;
    }
    if (b0 == 0xFF) {
      markBroken(i, n, bad_offset, truncated);
      return false;
    }
    if (i + 1 >= n) {
      markBroken(i, n, bad_offset, truncated);
      return false;
    }
    const unsigned char b1 = s[i + 1];
    if ((b1 >= 0x40 && b1 <= 0x7E) || (b1 >= 0x80 && b1 <= 0xFE)) {
      i += 2;
      continue;
    }
    if (b1 >= 0x30 && b1 <= 0x39) {
      if (i + 3 >= n) {
        markBroken(i, n, bad_offset, truncated);
        return false;
      }
      const unsigned char b2 = s[i + 2];
      const unsigned char b3 = s[i + 3];
      if (b2 < 0x81 || b2 > 0xFE || b3 < 0x30 || b3 > 0x39) {
        markBroken(i + 2, n, bad_offset, truncated);
        return false;
      }
      i += 4;
      continue;
    }
    markBroken(i + 1, n, bad_offset, truncated);
    return false;
  }
  return true;
}

DecodeResult decodeXmlValue(std::string_view raw,
                            std::string_view declared_charset) {
  DecodeResult result;
  if (raw.size() >= 3 &&
      static_cast<unsigned char>(raw[0]) == 0xEF &&
      static_cast<unsigned char>(raw[1]) == 0xBB &&
      static_cast<unsigned char>(raw[2]) == 0xBF) {
    raw.remove_prefix(3);
  }

  // XML entities can split a value into independently decodable literal
  // segments. Text around an entity is decoded by its actual bytes.
  std::size_t pos = 0;
  bool saw_non_ascii = false;
  while (pos < raw.size()) {
    const std::size_t end = segmentStartForEntity(raw, pos);
    const std::string_view segment = raw.substr(pos, end - pos);
    if (!segment.empty()) {
      std::size_t bad = 0;
      bool truncated = false;
      if (isAscii(segment)) {
        result.text.append(segment);
      } else {
        saw_non_ascii = true;
        if (isValidUtf8(segment, &bad, &truncated)) {
          result.text.append(segment);
          if (declared_charset == "GB18030" || declared_charset == "GBK" ||
              declared_charset == "GB2312") {
            result.used_utf8_for_gb_declaration = true;
          }
        } else {
          bool ok = false;
          std::string converted = decodeWithIconv(segment, "GB18030", &ok);
          if (ok) {
            result.text.append(converted);
          } else {
            result.failure =
                truncated || (bad < segment.size() &&
                              (static_cast<unsigned char>(segment[bad]) >= 0x80 &&
                               static_cast<unsigned char>(segment[bad]) <= 0xBF))
                    ? DecodeFailure::BrokenContinuation
                    : DecodeFailure::CharsetMismatch;
            result.bad_offset = pos + bad;
            return result;
          }
        }
      }
    }
    if (end >= raw.size()) {
      break;
    }
    pos = end;
    if (!appendEntity(raw, &pos, &result.text)) {
      result.failure = DecodeFailure::CharsetMismatch;
      result.bad_offset = pos;
      return result;
    }
  }

  if (!saw_non_ascii) {
    result.used_utf8_for_gb_declaration = false;
  }
  return result;
}

std::string trimAscii(std::string_view value) {
  std::size_t begin = 0;
  while (begin < value.size()) {
    const unsigned char c = static_cast<unsigned char>(value[begin]);
    if (c != ' ' && c != '\t' && c != '\r' && c != '\n' && c != '\f') {
      break;
    }
    ++begin;
  }
  std::size_t end = value.size();
  while (end > begin) {
    const unsigned char c = static_cast<unsigned char>(value[end - 1]);
    if (c != ' ' && c != '\t' && c != '\r' && c != '\n' && c != '\f') {
      break;
    }
    --end;
  }
  return std::string(value.substr(begin, end - begin));
}

}  // namespace gsb
