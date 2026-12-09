#pragma once

#include "ocean/types.hpp"

#include <fstream>
#include <string>

namespace ocean {

class JsonlAccountSink final : public AccountSink {
 public:
  explicit JsonlAccountSink(const std::string& path) : output_(path, std::ios::binary | std::ios::trunc) {
    if (!output_) {
      throw std::runtime_error("cannot open account output: " + path);
    }
  }

  bool good() const { return static_cast<bool>(output_); }

  void emit(const ObjectRecord& r) override {
    output_ << '{'
            << "\"object_id\":" << r.object_id << ','
            << "\"doc_index\":" << r.doc_index << ','
            << "\"depth\":" << r.depth << ','
            << "\"key_start\":" << r.key_token.start << ','
            << "\"key_end\":" << r.key_token.end << ','
            << "\"key_content_start\":" << r.key_content.start << ','
            << "\"key_content_end\":" << r.key_content.end << ','
            << "\"open_offset\":" << r.open_offset << ','
            << "\"close_offset\":";
    if (r.end_type == EndType::MatchedBrace) {
      output_ << r.close_offset;
    } else {
      output_ << "null";
    }
    output_ << ",\"end_type\":" << jsonQuote(endTypeName(r.end_type))
            << ",\"key_role\":" << jsonQuote(r.key_role)
            << ",\"key_raw\":" << jsonQuote(r.key_raw)
            << ",\"key_text\":" << jsonQuote(r.key_text)
            << ",\"key_path\":" << jsonQuote(r.key_path)
            << "}\n";
  }

  void close() { output_.close(); }

 private:
  std::ofstream output_;
};

inline std::string pendingJsonLine(const PendingView& p) {
  std::string line;
  line += '{';
  line += "\"object_id\":" + std::to_string(p.object_id) + ',';
  line += "\"doc_index\":" + std::to_string(p.doc_index) + ',';
  line += "\"depth\":" + std::to_string(p.depth) + ',';
  line += "\"key_start\":" + std::to_string(p.key_token.start) + ',';
  line += "\"key_end\":" + std::to_string(p.key_token.end) + ',';
  line += "\"key_content_start\":" + std::to_string(p.key_content.start) + ',';
  line += "\"key_content_end\":" + std::to_string(p.key_content.end) + ',';
  line += "\"open_offset\":" + std::to_string(p.open_offset) + ',';
  line += "\"key_role\":" + jsonQuote(p.key_role) + ',';
  line += "\"key_raw\":" + jsonQuote(p.key_raw) + ',';
  line += "\"key_text\":" + jsonQuote(p.key_text) + ',';
  line += "\"key_path\":" + jsonQuote(p.key_path);
  line += '}';
  return line;
}

}  // namespace ocean
