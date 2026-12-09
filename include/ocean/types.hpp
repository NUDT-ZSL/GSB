#pragma once

#include <cstdint>
#include <string>
#include <string_view>
#include <vector>

namespace ocean {

inline constexpr const char* kDocumentEndMarker = "@@OCEAN_DOC_END@@";
inline constexpr uint64_t kInvalidOffset = UINT64_MAX;

enum class EndType : uint8_t {
  MatchedBrace = 0,
  UnexpectedEof = 1,
};

inline const char* endTypeName(EndType type) {
  return type == EndType::MatchedBrace ? "brace" : "eof";
}

struct KeySpan {
  uint64_t start = 0;
  uint64_t end = 0;

  bool empty() const { return start == end; }
};

struct ObjectRecord {
  uint64_t object_id = 0;
  uint32_t doc_index = 0;
  uint32_t depth = 0;

  // Zero-based half-open byte ranges in the complete mixed stream.
  // key_start/key_end include the opening and closing quote.
  KeySpan key_token;
  KeySpan key_content;

  uint64_t open_offset = 0;
  uint64_t close_offset = kInvalidOffset;
  EndType end_type = EndType::MatchedBrace;

  // key_raw preserves source escape sequences; key_text is decoded for humans.
  std::string key_raw;
  std::string key_text;
  std::string key_path;
  std::string key_role;
};

struct PendingView {
  uint64_t object_id = 0;
  uint32_t doc_index = 0;
  uint32_t depth = 0;
  KeySpan key_token;
  KeySpan key_content;
  uint64_t open_offset = 0;
  std::string key_raw;
  std::string key_text;
  std::string key_path;
  std::string key_role;
};

struct PendingIdentity {
  uint64_t object_id = 0;
  uint32_t doc_index = 0;
  uint32_t depth = 0;
  KeySpan key_token;
  KeySpan key_content;
  uint64_t open_offset = 0;
};

class AccountSink {
 public:
  virtual ~AccountSink() = default;
  virtual void emit(const ObjectRecord& record) = 0;
};

class CountingSink final : public AccountSink {
 public:
  uint64_t records = 0;
  uint64_t checksum = 0;

  void emit(const ObjectRecord& record) override {
    ++records;
    checksum ^= record.object_id + record.doc_index + record.depth;
    checksum ^= record.key_token.start + record.key_token.end;
    checksum ^= record.open_offset +
                (record.end_type == EndType::MatchedBrace ? record.close_offset : 0);
  }
};

std::string jsonQuote(std::string_view value);
std::string decodeJsonString(std::string_view raw_content);
std::string readFileBinary(const std::string& path);
bool writeFileBinary(const std::string& path, const std::string& data);
uint64_t peakRssKb();

}  // namespace ocean
