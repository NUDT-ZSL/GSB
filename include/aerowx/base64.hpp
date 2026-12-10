#pragma once

#include <cstdint>
#include <string>
#include <string_view>
#include <vector>

namespace aerowx {

std::string base64_encode(std::string_view bytes);
bool base64_decode(std::string_view text, std::string& out);

} // namespace aerowx
