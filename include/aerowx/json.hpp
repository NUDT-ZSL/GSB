#pragma once

#include <cstdint>
#include <string>
#include <string_view>

namespace aerowx {

std::string json_escape(std::string_view text);
std::string json_quote(std::string_view text);
std::string json_nullable_string(std::string_view text, bool present);
std::string json_number(std::uint64_t value);
std::string json_float(double value, int precision = 6);
std::string json_bool(bool value);

} // namespace aerowx
