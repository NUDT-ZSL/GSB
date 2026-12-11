#pragma once

#include <cstdint>
#include <string>
#include <string_view>

namespace gsb {

void json_string(std::string& out, std::string_view value);
void json_key(std::string& out, std::string_view key);
void json_u64(std::string& out, std::uint64_t value);
void json_double(std::string& out, double value, int precision = 6);

}  // namespace gsb
