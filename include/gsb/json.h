#pragma once

#include <cstdint>
#include <string>
#include <string_view>

namespace gsb::json {

std::string escape(std::string_view value);
void append_escaped(std::string& out, std::string_view value);
std::string u64(std::uint64_t value);
std::string i64(std::int64_t value);
std::string boolean(bool value);

}  // namespace gsb::json
