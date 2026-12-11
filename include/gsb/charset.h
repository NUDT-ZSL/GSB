#pragma once

#include <cstddef>
#include <string>
#include <string_view>

namespace gsb {

enum class DecodeFailure {
  None,
  CharsetMismatch,
  BrokenContinuation,
};

struct DecodeResult {
  std::string text;
  DecodeFailure failure = DecodeFailure::None;
  std::size_t bad_offset = 0;
  bool used_utf8_for_gb_declaration = false;
};

// Decodes one complete XML value. The byte sequence, not the declaration, wins:
// strict UTF-8 is preferred for non-ASCII values, otherwise strict GB18030 is
// used. Invalid data is never replaced with U+FFFD.
DecodeResult decodeXmlValue(std::string_view raw, std::string_view declared_charset);

bool isValidUtf8(std::string_view bytes, std::size_t* bad_offset = nullptr,
                 bool* truncated = nullptr) noexcept;
bool isValidGb18030(std::string_view bytes, std::size_t* bad_offset = nullptr,
                    bool* truncated = nullptr) noexcept;

std::string trimAscii(std::string_view value);

}  // namespace gsb
