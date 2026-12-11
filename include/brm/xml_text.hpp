#pragma once

#include <cstddef>
#include <cstdint>
#include <string>
#include <string_view>

namespace brm {

std::string normalizeXmlLineEndings(std::string_view text);

std::string decodeXmlText(std::string_view text, bool* valid = nullptr,
                         std::string* error = nullptr);

bool containsIllegalXmlCharacter(std::string_view utf8_text,
                                 std::size_t* byte_offset = nullptr,
                                 char32_t* codepoint = nullptr);

std::size_t firstUtf8ByteDifference(std::string_view expected,
                                   std::string_view actual);

std::string encodeUtf8(char32_t codepoint);
std::string hexEncode(std::string_view bytes);
std::string jsonQuote(std::string_view text);

std::string utf8FragmentId(std::uint64_t byte_offset);

} // namespace brm
