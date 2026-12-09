#include "ocean/reference.hpp"

#include <chrono>
#include <stdexcept>
#include <utility>

namespace ocean {

namespace {

bool whitespace(char c) {
  return c == ' ' || c == '\t' || c == '\n' || c == '\r';
}

}  // namespace

class WholeReferenceParser {
 public:
  explicit WholeReferenceParser(std::string_view input) : input_(input) {}

  ReferenceResult run() {
    result_ = ReferenceResult{};
    ReferenceResult& result = result_;
    result.input_bytes = input_.size();

    while (pos_ < input_.size()) {
      skipWhitespace();
      if (pos_ >= input_.size()) break;

      if (input_[pos_] == '@') {
        if (!consumeMarker(result)) break;
        continue;
      }
      if (input_[pos_] != '{') {
        throw std::runtime_error("reference: unexpected byte at offset " +
                                 std::to_string(pos_));
      }

      ++result.documents_started;
      auto start = std::chrono::steady_clock::now();
      parseObject(KeySpan{pos_, pos_}, KeySpan{pos_, pos_}, std::string(),
                  std::string(), "$", "document_root");
      auto end = std::chrono::steady_clock::now();
      document_parse_ns_.push_back(static_cast<uint64_t>(
          std::chrono::duration_cast<std::chrono::nanoseconds>(end - start).count()));
    }

    for (const Frame& frame : stack_) {
      if (frame.is_object) emitRecord(frame, kInvalidOffset, EndType::UnexpectedEof, result);
    }
    for (const Frame& frame : stack_) {
      if (!frame.is_object) continue;
      PendingView view;
      view.object_id = frame.object_id;
      view.doc_index = frame.doc_index;
      view.depth = frame.depth;
      view.key_token = frame.key_token;
      view.key_content = frame.key_content;
      view.open_offset = frame.open_offset;
      view.key_raw = frame.key_raw;
      view.key_text = frame.key_text;
      view.key_path = frame.path;
      view.key_role = frame.role;
      result.pending.push_back(std::move(view));
    }

    result.markers_completed = markers_completed_;
    result.truncated_marker_prefix = truncated_marker_prefix_;
    result.document_parse_ns = std::move(document_parse_ns_);
    return std::move(result_);
  }

 private:
  struct Frame {
    bool is_object = false;
    uint64_t object_id = 0;
    uint32_t doc_index = 0;
    uint32_t depth = 0;
    uint64_t open_offset = 0;
    KeySpan key_token;
    KeySpan key_content;
    std::string key_raw;
    std::string key_text;
    std::string path;
    std::string role;
    uint32_t array_index = 0;
  };

  std::string_view input_;
  std::size_t pos_ = 0;
  uint32_t doc_index_ = 0;
  uint32_t markers_completed_ = 0;
  bool truncated_marker_prefix_ = false;
  uint64_t next_object_id_ = 1;
  std::vector<Frame> stack_;
  std::vector<uint64_t> document_parse_ns_;
  ReferenceResult result_;

  void skipWhitespace() {
    while (pos_ < input_.size() && whitespace(input_[pos_])) ++pos_;
  }

  bool consumeMarker(ReferenceResult& result) {
    const std::string marker = kDocumentEndMarker;
    if (input_.substr(pos_, marker.size()) == marker) {
      pos_ += marker.size();
      ++markers_completed_;
      ++doc_index_;
      result.markers_completed = markers_completed_;
      return true;
    }

    std::size_t remaining = input_.size() - pos_;
    if (remaining < marker.size() && marker.compare(0, remaining, input_, pos_, remaining) == 0) {
      truncated_marker_prefix_ = true;
      result.truncated_marker_prefix = true;
      pos_ = input_.size();
      return false;
    }
    throw std::runtime_error("reference: malformed document marker at offset " +
                             std::to_string(pos_));
  }

  void parseString(KeySpan& token, KeySpan& content, std::string& raw) {
    uint64_t start = static_cast<uint64_t>(pos_);
    if (pos_ >= input_.size() || input_[pos_] != '"') {
      throw std::runtime_error("reference: expected string at offset " + std::to_string(pos_));
    }
    ++pos_;
    bool escape = false;
    while (pos_ < input_.size()) {
      char c = input_[pos_];
      if (escape) {
        raw.push_back(c);
        escape = false;
        ++pos_;
        continue;
      }
      if (c == '\\') {
        raw.push_back(c);
        escape = true;
        ++pos_;
        continue;
      }
      if (c == '"') {
        token = KeySpan{start, static_cast<uint64_t>(pos_) + 1};
        content = KeySpan{start + 1, static_cast<uint64_t>(pos_)};
        ++pos_;
        return;
      }
      raw.push_back(c);
      ++pos_;
    }
    token = KeySpan{start, static_cast<uint64_t>(pos_)};
    content = KeySpan{start + 1, static_cast<uint64_t>(pos_)};
  }

  void skipBareToken() {
    while (pos_ < input_.size()) {
      char c = input_[pos_];
      if (whitespace(c) || c == ',' || c == '}' || c == ']' || c == ':') break;
      ++pos_;
    }
  }

  void parseValue(const KeySpan& key_token, const KeySpan& key_content,
                  const std::string& key_raw, const std::string& key_text,
                  const std::string& path, const std::string& role) {
    skipWhitespace();
    if (pos_ >= input_.size()) return;
    char c = input_[pos_];
    if (c == '"') {
      KeySpan token;
      KeySpan content;
      std::string raw;
      parseString(token, content, raw);
    } else if (c == '{') {
      parseObject(key_token, key_content, key_raw, key_text, path, role);
    } else if (c == '[') {
      parseArray(key_token, key_content, key_raw, key_text, path,
                 role == "member" ? "member_array" : "array_nested");
    } else {
      skipBareToken();
    }
  }

  void parseObject(const KeySpan& key_token, const KeySpan& key_content,
                   const std::string& key_raw, const std::string& key_text,
                   const std::string& path, const std::string& role) {
    uint64_t open_offset = static_cast<uint64_t>(pos_);
    if (pos_ >= input_.size() || input_[pos_] != '{') {
      throw std::runtime_error("reference: expected object at offset " + std::to_string(pos_));
    }
    ++pos_;

    Frame frame;
    frame.is_object = true;
    frame.object_id = next_object_id_++;
    frame.doc_index = doc_index_;
    frame.depth = static_cast<uint32_t>(stack_.size() + 1);
    frame.open_offset = open_offset;
    frame.key_token = key_token;
    frame.key_content = key_content;
    frame.key_raw = key_raw;
    frame.key_text = key_text;
    frame.path = path;
    frame.role = role;
    stack_.push_back(std::move(frame));

    skipWhitespace();
    if (pos_ >= input_.size()) return;
    if (input_[pos_] == '}') {
      uint64_t close = static_cast<uint64_t>(pos_);
      ++pos_;
      closeCurrentObject(close);
      return;
    }

    while (true) {
      skipWhitespace();
      if (pos_ >= input_.size()) return;
      if (input_[pos_] == '}') {
        uint64_t close = static_cast<uint64_t>(pos_);
        ++pos_;
        closeCurrentObject(close);
        return;
      }
      if (input_[pos_] != '"') {
        throw std::runtime_error("reference: expected object key at offset " +
                                 std::to_string(pos_));
      }

      KeySpan member_token;
      KeySpan member_content;
      std::string member_raw;
      parseString(member_token, member_content, member_raw);
      std::string member_text = decodeJsonString(member_raw);

      skipWhitespace();
      if (pos_ >= input_.size()) return;
      if (input_[pos_] != ':') {
        throw std::runtime_error("reference: expected colon at offset " +
                                 std::to_string(pos_));
      }
      ++pos_;
      skipWhitespace();
      if (pos_ >= input_.size()) return;

      std::string child_path = stack_.back().path + "/" + member_text;
      parseValue(member_token, member_content, member_raw, member_text, child_path, "member");

      skipWhitespace();
      if (pos_ >= input_.size()) return;
      if (input_[pos_] == ',') {
        ++pos_;
        continue;
      }
      if (input_[pos_] == '}') {
        uint64_t close = static_cast<uint64_t>(pos_);
        ++pos_;
        closeCurrentObject(close);
        return;
      }
      throw std::runtime_error("reference: expected comma or '}' at offset " +
                               std::to_string(pos_));
    }
  }

  void parseArray(const KeySpan& key_token, const KeySpan& key_content,
                  const std::string& key_raw, const std::string& key_text,
                  const std::string& path, const std::string& role) {
    uint64_t open_offset = static_cast<uint64_t>(pos_);
    if (pos_ >= input_.size() || input_[pos_] != '[') {
      throw std::runtime_error("reference: expected array at offset " + std::to_string(pos_));
    }
    ++pos_;

    Frame frame;
    frame.is_object = false;
    frame.doc_index = doc_index_;
    frame.depth = static_cast<uint32_t>(stack_.size() + 1);
    frame.open_offset = open_offset;
    frame.key_token = key_token;
    frame.key_content = key_content;
    frame.key_raw = key_raw;
    frame.key_text = key_text;
    frame.path = path;
    frame.role = role;
    stack_.push_back(std::move(frame));

    skipWhitespace();
    if (pos_ >= input_.size()) return;
    if (input_[pos_] == ']') {
      ++pos_;
      stack_.pop_back();
      return;
    }

    uint32_t index = 0;
    while (true) {
      skipWhitespace();
      if (pos_ >= input_.size()) return;
      std::string element_path = stack_.back().path + "/" + std::to_string(index);
      parseValue(key_token, key_content, key_raw, key_text, element_path, "array_element");

      skipWhitespace();
      if (pos_ >= input_.size()) return;
      if (input_[pos_] == ',') {
        ++pos_;
        ++index;
        continue;
      }
      if (input_[pos_] == ']') {
        ++pos_;
        stack_.pop_back();
        return;
      }
      throw std::runtime_error("reference: expected comma or ']' at offset " +
                               std::to_string(pos_));
    }
  }

  void closeCurrentObject(uint64_t close_offset) {
    Frame frame = std::move(stack_.back());
    stack_.pop_back();
    emitRecord(frame, close_offset, EndType::MatchedBrace, result_);
  }

  void emitRecord(const Frame& frame, uint64_t close_offset, EndType end_type,
                  ReferenceResult& result) {
    ObjectRecord record;
    record.object_id = frame.object_id;
    record.doc_index = frame.doc_index;
    record.depth = frame.depth;
    record.key_token = frame.key_token;
    record.key_content = frame.key_content;
    record.open_offset = frame.open_offset;
    record.close_offset = close_offset;
    record.end_type = end_type;
    record.key_raw = frame.key_raw;
    record.key_text = frame.key_text;
    record.key_path = frame.path;
    record.key_role = frame.role;
    result.records.push_back(std::move(record));
  }
};

ReferenceResult parseWholeStream(std::string_view input) {
  WholeReferenceParser parser(input);
  return parser.run();
}

}  // namespace ocean
