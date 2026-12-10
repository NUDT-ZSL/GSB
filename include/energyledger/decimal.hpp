#pragma once

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <limits>
#include <string>
#include <string_view>

namespace energyledger {

struct Decimal {
  __int128 mantissa = 0;
  int scale = 0;
  bool finite = true;
  std::string raw;
};

inline std::string Int128ToString(__int128 value) {
  if (value == 0) return "0";
  bool negative = value < 0;
  __int128 magnitude = negative ? -value : value;
  std::string digits;
  while (magnitude > 0) {
    digits.push_back(static_cast<char>('0' + static_cast<int>(magnitude % 10)));
    magnitude /= 10;
  }
  if (negative) digits.push_back('-');
  std::reverse(digits.begin(), digits.end());
  return digits;
}

inline Decimal ParseDecimal(std::string_view input) {
  Decimal result;
  result.raw = std::string(input);
  std::string text;
  text.reserve(input.size());
  for (char ch : input) {
    if (!std::isspace(static_cast<unsigned char>(ch))) text.push_back(ch);
  }
  if (text.empty()) {
    result.finite = false;
    return result;
  }
  std::string lower;
  lower.resize(text.size());
  std::transform(text.begin(), text.end(), lower.begin(),
                 [](unsigned char ch) { return static_cast<char>(std::tolower(ch)); });
  if (lower == "nan" || lower == "+nan" || lower == "-nan") {
    result.finite = false;
    return result;
  }
  if (lower == "inf" || lower == "+inf" || lower == "-inf" ||
      lower == "infinity" || lower == "+infinity" || lower == "-infinity") {
    result.finite = false;
    result.mantissa = text[0] == '-' ? -1 : 1;
    return result;
  }

  size_t pos = 0;
  bool negative = false;
  if (text[pos] == '+' || text[pos] == '-') {
    negative = text[pos] == '-';
    ++pos;
  }
  const size_t dot = text.find('.', pos);
  const std::string integer_part =
      dot == std::string::npos ? text.substr(pos) : text.substr(pos, dot - pos);
  const std::string fraction_part =
      dot == std::string::npos ? std::string() : text.substr(dot + 1);

  __int128 mantissa = 0;
  for (char ch : integer_part) {
    if (ch < '0' || ch > '9') {
      result.finite = false;
      return result;
    }
    mantissa = mantissa * 10 + (ch - '0');
  }
  for (char ch : fraction_part) {
    if (ch < '0' || ch > '9') {
      result.finite = false;
      return result;
    }
    mantissa = mantissa * 10 + (ch - '0');
  }
  result.scale = static_cast<int>(fraction_part.size());
  result.mantissa = negative ? -mantissa : mantissa;
  result.finite = true;
  return result;
}

inline __int128 DecimalPower10(int exponent) {
  __int128 value = 1;
  for (int i = 0; i < exponent; ++i) value *= 10;
  return value;
}

inline int DecimalCompare(const Decimal& left, const Decimal& right) {
  if (!left.finite || !right.finite) return 0;
  __int128 a = left.mantissa;
  __int128 b = right.mantissa;
  if (left.scale < right.scale) a *= DecimalPower10(right.scale - left.scale);
  if (right.scale < left.scale) b *= DecimalPower10(left.scale - right.scale);
  if (a < b) return -1;
  if (a > b) return 1;
  return 0;
}

inline bool DecimalEquals(const Decimal& left, const Decimal& right) {
  return DecimalCompare(left, right) == 0;
}

inline Decimal DecimalSubtract(const Decimal& left, const Decimal& right) {
  Decimal result;
  result.finite = left.finite && right.finite;
  result.scale = std::max(left.scale, right.scale);
  __int128 a = left.mantissa;
  __int128 b = right.mantissa;
  if (left.scale < result.scale) a *= DecimalPower10(result.scale - left.scale);
  if (right.scale < result.scale) b *= DecimalPower10(result.scale - right.scale);
  result.mantissa = a - b;
  return result;
}

inline Decimal DecimalMultiply(const Decimal& left, const Decimal& right) {
  Decimal result;
  result.finite = left.finite && right.finite;
  result.scale = left.scale + right.scale;
  result.mantissa = left.mantissa * right.mantissa;
  return result;
}

inline long double DecimalToLongDouble(const Decimal& value) {
  if (!value.finite) return std::numeric_limits<long double>::quiet_NaN();
  return static_cast<long double>(value.mantissa) /
         static_cast<long double>(DecimalPower10(value.scale));
}

inline std::string DecimalToString(const Decimal& value) {
  if (!value.finite) return value.raw.empty() ? "non-finite" : value.raw;
  bool negative = value.mantissa < 0;
  std::string digits = Int128ToString(negative ? -value.mantissa : value.mantissa);
  if (value.scale <= 0) {
    return (negative ? "-" : "") + digits;
  }
  if (static_cast<int>(digits.size()) <= value.scale) {
    digits.insert(digits.begin(), static_cast<size_t>(value.scale - digits.size() + 1), '0');
  }
  size_t split = digits.size() - static_cast<size_t>(value.scale);
  digits.insert(digits.begin() + static_cast<ptrdiff_t>(split), '.');
  return (negative ? "-" : "") + digits;
}

}  // namespace energyledger
