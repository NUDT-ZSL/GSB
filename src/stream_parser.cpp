#include "gsb/stream_parser.h"

#include <algorithm>
#include <array>
#include <cctype>
#include <limits>
#include <map>
#include <stdexcept>
#include <string>
#include <unordered_map>
#include <utility>

namespace gsb {
namespace {

constexpr std::size_t kNpos = std::numeric_limits<std::size_t>::max();

bool is_space(unsigned char ch) {
  return ch == ' ' || ch == '\t' || ch == '\n' || ch == '\r';
}

bool is_ascii_alpha(unsigned char ch) {
  return (ch >= 'A' && ch <= 'Z') || (ch >= 'a' && ch <= 'z');
}

bool is_ascii_digit(unsigned char ch) { return ch >= '0' && ch <= '9'; }

int hex_value(unsigned char ch) {
  if (ch >= '0' && ch <= '9') return ch - '0';
  if (ch >= 'a' && ch <= 'f') return ch - 'a' + 10;
  if (ch >= 'A' && ch <= 'F') return ch - 'A' + 10;
  return -1;
}

bool valid_xml_codepoint(std::uint32_t cp) {
  return cp == 0x09 || cp == 0x0A || cp == 0x0D ||
         (cp >= 0x20 && cp <= 0xD7FF) ||
         (cp >= 0xE000 && cp <= 0xFFFD) ||
         (cp >= 0x10000 && cp <= 0x10FFFF);
}

struct Utf8Codepoint {
  bool ok = false;
  std::uint32_t codepoint = 0;
  std::size_t length = 0;
};

Utf8Codepoint decode_utf8(std::string_view input, std::size_t offset) {
  if (offset >= input.size()) return {};
  const auto first = static_cast<unsigned char>(input[offset]);
  if (first < 0x80) {
    return {true, first, 1};
  }

  std::size_t length = 0;
  std::uint32_t cp = 0;
  if ((first & 0xE0) == 0xC0) {
    length = 2;
    cp = first & 0x1F;
  } else if ((first & 0xF0) == 0xE0) {
    length = 3;
    cp = first & 0x0F;
  } else if ((first & 0xF8) == 0xF0) {
    length = 4;
    cp = first & 0x07;
  } else {
    return {};
  }
  if (offset + length > input.size()) return {};
  for (std::size_t i = 1; i < length; ++i) {
    const auto ch = static_cast<unsigned char>(input[offset + i]);
    if ((ch & 0xC0) != 0x80) return {};
    cp = (cp << 6) | (ch & 0x3F);
  }
  if ((length == 2 && cp < 0x80) || (length == 3 && cp < 0x800) ||
      (length == 4 && cp < 0x10000)) {
    return {};
  }
  if (cp >= 0xD800 && cp <= 0xDFFF) return {};
  if (cp > 0x10FFFF) return {};
  return {true, cp, length};
}

void append_utf8(std::string& out, std::uint32_t cp) {
  if (cp <= 0x7F) {
    out.push_back(static_cast<char>(cp));
  } else if (cp <= 0x7FF) {
    out.push_back(static_cast<char>(0xC0 | (cp >> 6)));
    out.push_back(static_cast<char>(0x80 | (cp & 0x3F)));
  } else if (cp <= 0xFFFF) {
    out.push_back(static_cast<char>(0xE0 | (cp >> 12)));
    out.push_back(static_cast<char>(0x80 | ((cp >> 6) & 0x3F)));
    out.push_back(static_cast<char>(0x80 | (cp & 0x3F)));
  } else {
    out.push_back(static_cast<char>(0xF0 | (cp >> 18)));
    out.push_back(static_cast<char>(0x80 | ((cp >> 12) & 0x3F)));
    out.push_back(static_cast<char>(0x80 | ((cp >> 6) & 0x3F)));
    out.push_back(static_cast<char>(0x80 | (cp & 0x3F)));
  }
}

bool name_start(std::string_view input, std::size_t pos, std::size_t& length) {
  if (pos >= input.size()) return false;
  const auto ch = static_cast<unsigned char>(input[pos]);
  if (ch < 0x80) {
    if (is_ascii_alpha(ch) || ch == '_' || ch == ':') {
      length = 1;
      return true;
    }
    return false;
  }
  const Utf8Codepoint decoded = decode_utf8(input, pos);
  if (!decoded.ok || !valid_xml_codepoint(decoded.codepoint)) return false;
  length = decoded.length;
  return true;
}

bool name_char(std::string_view input, std::size_t pos, std::size_t& length) {
  if (pos >= input.size()) return false;
  const auto ch = static_cast<unsigned char>(input[pos]);
  if (ch < 0x80) {
    if (is_ascii_alpha(ch) || is_ascii_digit(ch) || ch == '_' || ch == '-' ||
        ch == '.' || ch == ':') {
      length = 1;
      return true;
    }
    return false;
  }
  return name_start(input, pos, length);
}

struct Decoded {
  std::string value;
  bool ok = true;
  std::size_t error_pos = 0;
  std::string error;
};

Decoded decode_character_data(std::string_view input, std::size_t begin,
                              std::size_t end) {
  Decoded result;
  result.value.reserve(end - begin);
  std::size_t pos = begin;
  while (pos < end) {
    const auto ch = static_cast<unsigned char>(input[pos]);
    if (ch == '&') {
      const std::size_t semi = input.find(';', pos + 1);
      if (semi == std::string_view::npos || semi >= end || semi - pos > 32) {
        result.ok = false;
        result.error_pos = pos;
        result.error = "unterminated entity reference";
        return result;
      }
      const std::string_view name = input.substr(pos + 1, semi - pos - 1);
      if (name == "amp") {
        result.value.push_back('&');
      } else if (name == "lt") {
        result.value.push_back('<');
      } else if (name == "gt") {
        result.value.push_back('>');
      } else if (name == "quot") {
        result.value.push_back('"');
      } else if (name == "apos") {
        result.value.push_back('\'');
      } else if (!name.empty() && name.front() == '#') {
        bool hex = name.size() > 1 && (name[1] == 'x' || name[1] == 'X');
        std::size_t digit_begin = hex ? 2 : 1;
        if (digit_begin >= name.size()) {
          result.ok = false;
          result.error_pos = pos;
          result.error = "empty numeric character reference";
          return result;
        }
        std::uint32_t cp = 0;
        for (std::size_t i = digit_begin; i < name.size(); ++i) {
          const int digit =
              hex ? hex_value(static_cast<unsigned char>(name[i]))
                  : (is_ascii_digit(static_cast<unsigned char>(name[i]))
                         ? name[i] - '0'
                         : -1);
          if (digit < 0) {
            result.ok = false;
            result.error_pos = pos;
            result.error = "invalid numeric character reference";
            return result;
          }
          cp = cp * (hex ? 16u : 10u) + static_cast<std::uint32_t>(digit);
          if (cp > 0x10FFFF) {
            result.ok = false;
            result.error_pos = pos;
            result.error = "character reference out of range";
            return result;
          }
        }
        if (!valid_xml_codepoint(cp)) {
          result.ok = false;
          result.error_pos = pos;
          result.error = "illegal XML character reference";
          return result;
        }
        append_utf8(result.value, cp);
      } else {
        result.ok = false;
        result.error_pos = pos;
        result.error = "unknown entity reference";
        return result;
      }
      pos = semi + 1;
      continue;
    }

    const Utf8Codepoint decoded = decode_utf8(input, pos);
    if (!decoded.ok || !valid_xml_codepoint(decoded.codepoint)) {
      result.ok = false;
      result.error_pos = pos;
      result.error = "illegal UTF-8 or XML character";
      return result;
    }
    result.value.append(input.substr(pos, decoded.length));
    pos += decoded.length;
  }
  return result;
}

Decoded validate_character_data(std::string_view input, std::size_t begin,
                                std::size_t end) {
  Decoded result;
  result.value.reserve(end - begin);
  std::size_t pos = begin;
  while (pos < end) {
    const Utf8Codepoint decoded = decode_utf8(input, pos);
    if (!decoded.ok || !valid_xml_codepoint(decoded.codepoint)) {
      result.ok = false;
      result.error_pos = pos;
      result.error = "illegal UTF-8 or XML character";
      return result;
    }
    result.value.append(input.substr(pos, decoded.length));
    pos += decoded.length;
  }
  return result;
}

std::string concatenate_segments(const std::vector<TextSegment>& segments) {
  std::string out;
  for (const TextSegment& segment : segments) {
    if (segment.category == TextCategory::element_text ||
        segment.category == TextCategory::tail_text ||
        segment.category == TextCategory::cdata) {
      out += segment.content;
    }
  }
  return out;
}

void segment_bounds(const std::vector<TextSegment>& segments, ByteRange fallback,
                    ByteRange& out) {
  bool found = false;
  for (const TextSegment& segment : segments) {
    if (segment.category == TextCategory::comment) continue;
    if (!found) {
      out.begin = segment.range.begin;
      out.end = segment.range.end;
      found = true;
    } else {
      out.begin = std::min(out.begin, segment.range.begin);
      out.end = std::max(out.end, segment.range.end);
    }
  }
  if (!found) out = fallback;
}

struct ScanFrame {
  std::string name;
  std::string path;
  std::unordered_map<std::string, std::uint64_t> child_counts;
};

class FrameScanner {
 public:
  enum class Mode {
    text,
    tag_name,
    tag,
    quote_double,
    quote_single,
    comment,
    cdata,
    pi,
    doctype,
    after_lt,
    after_bang,
    bang_dash,
    cdata_prefix,
  };

  enum class TagKind { start, end };

  void reset() {
    mode_ = Mode::text;
    root_seen_ = false;
    root_name_.clear();
    depth_ = 0;
    tag_kind_ = TagKind::start;
    tag_name_.clear();
    tag_name_done_ = false;
    tag_last_significant_slash_ = false;
    tag_start_ = 0;
    stack_.clear();
    prefix_.clear();
    doctype_bracket_depth_ = 0;
  }

  std::size_t scan(std::string_view input, std::size_t begin) {
    std::size_t i = begin;
    while (i < input.size()) {
      switch (mode_) {
        case Mode::text: {
          const char ch = input[i];
          if (ch != '<') {
            ++i;
            break;
          }
          if (root_seen_ && depth_ > 0 && starts_with(input, i, "<?xml")) {
            const std::size_t after = i + 5;
            if (after < input.size() &&
                (is_space(static_cast<unsigned char>(input[after])) ||
                 input[after] == '?')) {
              return i;
            }
            if (after >= input.size()) return pause(i);
          }
          if (i + 1 >= input.size()) return pause(i);
          if (input[i + 1] == '?') {
            if (i + 2 >= input.size()) return pause(i);
            mode_ = Mode::pi;
            i += 2;
          } else if (input[i + 1] == '!') {
            if (i + 3 >= input.size()) return pause(i);
            if (input.compare(i, 4, "<!--") == 0) {
              mode_ = Mode::comment;
              i += 4;
            } else if (i + 9 <= input.size() &&
                       input.compare(i, 9, "<![CDATA[") == 0) {
              mode_ = Mode::cdata;
              i += 9;
            } else if (i + 2 < input.size() && input[i + 2] == '[') {
              prefix_.clear();
              mode_ = Mode::cdata_prefix;
              i += 2;
            } else {
              doctype_bracket_depth_ = 0;
              mode_ = Mode::doctype;
              i += 2;
            }
          } else if (input[i + 1] == '/') {
            tag_kind_ = TagKind::end;
            tag_start_ = i;
            tag_name_.clear();
            tag_name_done_ = false;
            i += 2;
            mode_ = Mode::tag_name;
          } else {
            std::size_t length = 0;
            if (!name_start(input, i + 1, length)) {
              ++i;
              break;
            }
            tag_kind_ = TagKind::start;
            tag_start_ = i;
            tag_name_.clear();
            tag_name_done_ = false;
            tag_last_significant_slash_ = false;
            mode_ = Mode::tag_name;
            ++i;
          }
          break;
        }
        case Mode::after_lt: {
          mode_ = Mode::text;
          break;
        }
        case Mode::after_bang: {
          mode_ = Mode::doctype;
          break;
        }
        case Mode::bang_dash: {
          mode_ = Mode::comment;
          break;
        }
        case Mode::cdata_prefix: {
          prefix_.push_back(input[i]);
          ++i;
          if (prefix_.size() == 7) {
            if (prefix_ == "[CDATA[") {
              mode_ = Mode::cdata;
            } else {
              doctype_bracket_depth_ = 0;
              mode_ = Mode::doctype;
            }
            prefix_.clear();
          }
          break;
        }
        case Mode::tag_name: {
          const char ch = input[i];
          if (is_space(static_cast<unsigned char>(ch))) {
            tag_name_done_ = true;
            tag_last_significant_slash_ = false;
            mode_ = Mode::tag;
            ++i;
            continue;
          }
          if (ch == '>') {
            tag_name_done_ = true;
            tag_last_significant_slash_ = false;
            const std::size_t result = finish_tag(i + 1);
            if (result != kNpos) return result;
            ++i;
            continue;
          }
          if (ch == '/') {
            tag_name_done_ = true;
            tag_last_significant_slash_ = true;
            mode_ = Mode::tag;
            ++i;
            continue;
          }
          tag_name_.push_back(ch);
          ++i;
          break;
        }
        case Mode::tag: {
          const char ch = input[i];
          if (ch == '"') {
            mode_ = Mode::quote_double;
            tag_last_significant_slash_ = false;
            ++i;
          } else if (ch == '\'') {
            mode_ = Mode::quote_single;
            tag_last_significant_slash_ = false;
            ++i;
          } else if (ch == '>') {
            const std::size_t result = finish_tag(i + 1);
            if (result != kNpos) return result;
            ++i;
          } else if (is_space(static_cast<unsigned char>(ch))) {
            ++i;
          } else if (ch == '/') {
            tag_last_significant_slash_ = true;
            ++i;
          } else {
            tag_last_significant_slash_ = false;
            ++i;
          }
          break;
        }
        case Mode::quote_double:
        case Mode::quote_single: {
          const char quote = mode_ == Mode::quote_double ? '"' : '\'';
          if (input[i] == quote) {
            mode_ = Mode::tag;
            ++i;
            break;
          }
          if (input[i] == '<') {
            if (root_seen_ && starts_with(input, i, "<?xml")) {
              const std::size_t after = i + 5;
              if (after < input.size() &&
                  (is_space(static_cast<unsigned char>(input[after])) ||
                   input[after] == '?')) {
                return i;
              }
              if (after >= input.size()) return pause(i);
            }
            if (root_seen_ && !root_name_.empty()) {
              const std::size_t pattern_size = 2 + root_name_.size();
              const std::size_t available = input.size() - i;
              const std::size_t compare = std::min(pattern_size, available);
              bool prefix = available > 0;
              for (std::size_t j = 0; j < compare; ++j) {
                const char expected =
                    j == 0 ? '<' : (j == 1 ? '/' : root_name_[j - 2]);
                if (input[i + j] != expected) {
                  prefix = false;
                  break;
                }
              }
              if (prefix) {
                if (available <= pattern_size) return pause(i);
                const char after = input[i + pattern_size];
                if (is_space(static_cast<unsigned char>(after)) || after == '>') {
                  const std::size_t gt = input.find('>', i);
                  if (gt == std::string_view::npos) return pause(i);
                  return gt + 1;
                }
              }
            }
          }
          ++i;
          break;
        }
        case Mode::comment: {
          const std::size_t found = input.find("-->", i);
          if (found == std::string_view::npos) {
            return pause(input.size() >= 2 ? input.size() - 2 : i);
          }
          i = found + 3;
          mode_ = Mode::text;
          break;
        }
        case Mode::cdata: {
          const std::size_t found = input.find("]]>", i);
          if (found == std::string_view::npos) {
            return pause(input.size() >= 2 ? input.size() - 2 : i);
          }
          i = found + 3;
          mode_ = Mode::text;
          break;
        }
        case Mode::pi: {
          const std::size_t found = input.find("?>", i);
          if (found == std::string_view::npos) {
            return pause(input.size() >= 1 ? input.size() - 1 : i);
          }
          i = found + 2;
          mode_ = Mode::text;
          break;
        }
        case Mode::doctype: {
          const char ch = input[i];
          if (ch == '[') {
            ++doctype_bracket_depth_;
          } else if (ch == ']' && doctype_bracket_depth_ > 0) {
            --doctype_bracket_depth_;
          } else if (ch == '>' && doctype_bracket_depth_ == 0) {
            mode_ = Mode::text;
          }
          ++i;
          break;
        }
      }
    }
    return pause(input.size());
  }

  std::size_t resume() const { return resume_; }

  std::vector<Pending> pending(std::uint64_t doc_index, std::uint64_t base,
                               std::uint64_t buffered_end) const {
    std::vector<Pending> result;
    if (!root_seen_ && mode_ == Mode::text) return result;
    Pending item;
    item.doc_index = doc_index;
    if (!stack_.empty()) {
      const bool opening =
          tag_kind_ == TagKind::start &&
          (mode_ == Mode::tag || mode_ == Mode::tag_name ||
           mode_ == Mode::quote_double || mode_ == Mode::quote_single);
      if (opening && !tag_name_.empty()) {
        const ScanFrame& parent = stack_.back();
        auto it = parent.child_counts.find(tag_name_);
        const std::uint64_t next =
            (it == parent.child_counts.end() ? 0 : it->second) + 1;
        item.path = parent.path + "/" + tag_name_ + "[" +
                    std::to_string(next) + "]";
      } else {
        item.path = stack_.back().path;
      }
    } else if (!tag_name_.empty()) {
      item.path = "/" + tag_name_;
    }
    item.range.begin = base + tag_start_;
    item.range.end = buffered_end;
    switch (mode_) {
      case Mode::quote_double:
      case Mode::quote_single:
        item.phase = "attribute_value";
        item.reason_if_stream_ends = RejectReason::attribute_quote_unclosed;
        break;
      case Mode::tag:
      case Mode::tag_name:
        item.phase = tag_kind_ == TagKind::end ? "end_tag" : "start_tag";
        item.reason_if_stream_ends = RejectReason::element_unclosed;
        break;
      case Mode::comment:
        item.phase = "comment";
        item.reason_if_stream_ends = RejectReason::element_unclosed;
        break;
      case Mode::cdata:
      case Mode::cdata_prefix:
        item.phase = "cdata";
        item.reason_if_stream_ends = RejectReason::element_unclosed;
        break;
      case Mode::pi:
        item.phase = "processing_instruction";
        item.reason_if_stream_ends = RejectReason::element_unclosed;
        break;
      case Mode::doctype:
        item.phase = "doctype";
        item.reason_if_stream_ends = RejectReason::element_unclosed;
        break;
      default:
        item.phase = "text";
        item.reason_if_stream_ends = RejectReason::element_unclosed;
        break;
    }
    if (item.range.begin > buffered_end) item.range.begin = buffered_end;
    result.push_back(std::move(item));
    return result;
  }

  bool root_seen() const { return root_seen_; }
  std::string_view root_name() const { return root_name_; }

 private:
  static bool starts_with(std::string_view input, std::size_t begin,
                          std::string_view needle) {
    return begin + needle.size() <= input.size() &&
           input.compare(begin, needle.size(), needle) == 0;
  }

  static bool starts_with_end_tag(std::string_view input, std::size_t begin,
                                  std::string_view root) {
    if (!starts_with(input, begin, "</")) return false;
    const std::size_t name_begin = begin + 2;
    if (name_begin + root.size() > input.size()) return false;
    if (input.compare(name_begin, root.size(), root) != 0) return false;
    const std::size_t after = name_begin + root.size();
    return after < input.size() &&
           (is_space(static_cast<unsigned char>(input[after])) ||
            input[after] == '>');
  }

  std::size_t finish_tag(std::size_t after_gt) {
    const bool self_closing = tag_last_significant_slash_;
    if (tag_kind_ == TagKind::start) {
      if (!root_seen_) {
        root_seen_ = true;
        root_name_ = tag_name_;
        depth_ = 1;
        if (!self_closing) {
          ScanFrame frame;
          frame.name = tag_name_;
          frame.path = "/" + tag_name_;
          stack_.push_back(std::move(frame));
        }
        mode_ = Mode::text;
        if (self_closing) {
          root_seen_ = false;
          root_name_.clear();
          return after_gt;
        }
        return kNpos;
      }

      if (!stack_.empty()) {
        ScanFrame& parent = stack_.back();
        const std::uint64_t ordinal = ++parent.child_counts[tag_name_];
        ScanFrame child;
        child.name = tag_name_;
        child.path = parent.path + "/" + tag_name_ + "[" +
                     std::to_string(ordinal) + "]";
        if (!self_closing) {
          stack_.push_back(std::move(child));
        }
      }
      if (!self_closing) ++depth_;
      mode_ = Mode::text;
      return kNpos;
    }

    mode_ = Mode::text;
    if (!root_seen_) return kNpos;
    if (!stack_.empty() && stack_.front().name == root_name_ &&
        tag_name_ == root_name_) {
      return after_gt;
    }
    if (!stack_.empty()) {
      if (stack_.back().name == tag_name_) {
        stack_.pop_back();
      } else {
        bool matched = false;
        for (std::size_t i = stack_.size(); i > 0; --i) {
          if (stack_[i - 1].name == tag_name_) {
            stack_.resize(i - 1);
            matched = true;
            break;
          }
        }
        if (!matched) {
          depth_ = stack_.size();
          return kNpos;
        }
      }
    }
    depth_ = stack_.size();
    return kNpos;
  }

  Mode mode_ = Mode::text;
  bool root_seen_ = false;
  std::string root_name_;
  std::uint64_t depth_ = 0;
  TagKind tag_kind_ = TagKind::start;
  std::string tag_name_;
  bool tag_name_done_ = false;
  bool tag_last_significant_slash_ = false;
  std::size_t tag_start_ = 0;
  std::vector<ScanFrame> stack_;
  std::string prefix_;
  int doctype_bracket_depth_ = 0;
  std::size_t resume_ = 0;

  std::size_t pause(std::size_t position) {
    resume_ = position;
    return kNpos;
  }
};

struct Node {
  std::string name;
  std::string path;
  std::string parent_path;
  std::string id;
  bool has_id = false;
  bool duplicate_id = false;
  std::uint32_t id_occurrence = 0;
  bool empty = false;
  bool self_closing = false;
  bool rejected = false;
  std::uint64_t ordinal = 0;
  std::size_t start = 0;
  std::size_t content_start = 0;
  std::size_t end_tag_start = 0;
  std::size_t end = 0;
  std::vector<Attribute> attributes;
  std::vector<TextSegment> text_segments;
  std::vector<TextSegment> tail_segments;
  std::vector<std::unique_ptr<Node>> children;
  std::unordered_map<std::string, std::uint64_t> child_counts;
  Node* parent = nullptr;
};

enum class TagError {
  none,
  illegal_name,
  attribute_quote_unclosed,
  invalid_attribute,
  element_unclosed,
};

struct TagParse {
  bool ok = false;
  TagError error = TagError::none;
  std::string name;
  std::vector<Attribute> attributes;
  bool self_closing = false;
  std::size_t start = 0;
  std::size_t name_begin = 0;
  std::size_t name_end = 0;
  std::size_t end = 0;
  std::size_t error_pos = 0;
  std::size_t recover = 0;
  std::string detail;
};

class DocumentParser {
 public:
  DocumentParser(std::string_view document, std::uint64_t base,
                 std::uint64_t doc_index, const ParseOptions& options,
                 std::uint64_t& next_ordinal)
      : document_(document),
        base_(base),
        doc_index_(doc_index),
        options_(options),
        next_ordinal_(next_ordinal) {}

  void parse(std::vector<Element>* elements, std::vector<Reject>* rejects,
             DocumentAudit* audit) {
    elements_ = elements;
    rejects_ = rejects;
    audit_ = audit;
    audit_->doc_index = doc_index_;
    std::size_t document_begin = 0;
    if (document_.size() >= 3 &&
        static_cast<unsigned char>(document_[0]) == 0xEF &&
        static_cast<unsigned char>(document_[1]) == 0xBB &&
        static_cast<unsigned char>(document_[2]) == 0xBF) {
      document_begin = 3;
    }
    while (document_begin < document_.size() &&
           is_space(static_cast<unsigned char>(document_[document_begin]))) {
      ++document_begin;
    }
    audit_->range = {base_ + static_cast<std::uint64_t>(document_begin),
                     base_ + static_cast<std::uint64_t>(document_.size())};
    audit_->status = DocumentStatus::complete;

    std::size_t pos = skip_misc(0);
    if (pos >= document_.size()) {
      reject_document(RejectReason::illegal_element_name, pos,
                      "document contains no root element");
      finish_audit();
      return;
    }
    if (document_[pos] != '<' || pos + 1 >= document_.size() ||
        document_[pos + 1] == '/' || document_[pos + 1] == '!' ||
        document_[pos + 1] == '?') {
      reject_document(RejectReason::illegal_element_name, pos,
                      "document root is not an element");
      finish_audit();
      return;
    }

    TagParse root = parse_start_tag(pos);
    if (!root.ok) {
      reject_tag(root, "");
      reject_document(reason_for_tag(root.error), root.error_pos,
                      root.detail.empty() ? "invalid document root"
                                          : root.detail);
      finish_audit();
      return;
    }

    root_node_ = std::make_unique<Node>();
    root_node_->name = root.name;
    root_node_->path = "/" + root.name;
    root_node_->ordinal = next_ordinal_++;
    root_node_->start = root.start;
    root_node_->content_start = root.end;
    root_node_->self_closing = root.self_closing;
    root_node_->attributes = std::move(root.attributes);
    root_node_->end = root.end;
    read_identity(root_node_.get());
    if (root.self_closing) {
      root_node_->empty = true;
      stack_.clear();
    } else {
      stack_.push_back(root_node_.get());
    }
    pos = root.end;

    while (pos < document_.size() && !stack_.empty()) {
      if (document_[pos] != '<') {
        const std::size_t next_lt = document_.find('<', pos);
        const std::size_t end =
            next_lt == std::string_view::npos ? document_.size() : next_lt;
        append_text(pos, end);
        pos = end;
        continue;
      }

      if (starts_with(pos, "<!--")) {
        const std::size_t close = document_.find("-->", pos + 4);
        if (close == std::string_view::npos) {
          reject_current(RejectReason::element_unclosed, pos, document_.size(),
                         "unterminated comment");
          pos = document_.size();
          break;
        }
        if (options_.track_comments) {
          Decoded decoded =
              validate_character_data(document_, pos + 4, close);
          if (!decoded.ok) {
            reject_current(RejectReason::illegal_text_character,
                           decoded.error_pos, decoded.error_pos + 1,
                           decoded.error);
          } else {
            TextSegment segment;
            segment.category = TextCategory::comment;
            segment.range = {absolute(pos), absolute(close + 3)};
            segment.content = std::move(decoded.value);
            append_segment(std::move(segment));
          }
        }
        pos = close + 3;
        continue;
      }

      if (starts_with(pos, "<![CDATA[")) {
        const std::size_t close = document_.find("]]>", pos + 9);
        if (close == std::string_view::npos) {
          reject_current(RejectReason::element_unclosed, pos, document_.size(),
                         "unterminated CDATA");
          pos = document_.size();
          break;
        }
        Decoded decoded = validate_character_data(document_, pos + 9, close);
        if (!decoded.ok) {
          reject_current(RejectReason::illegal_text_character, decoded.error_pos,
                         decoded.error_pos + 1, decoded.error);
        } else {
          TextSegment segment;
          segment.category = TextCategory::cdata;
          segment.cdata = true;
          segment.range = {absolute(pos), absolute(close + 3)};
          segment.content = std::move(decoded.value);
          append_segment(std::move(segment));
        }
        pos = close + 3;
        continue;
      }

      if (starts_with(pos, "<?")) {
        const std::size_t close = document_.find("?>", pos + 2);
        if (close == std::string_view::npos) {
          reject_current(RejectReason::element_unclosed, pos, document_.size(),
                         "unterminated processing instruction");
          pos = document_.size();
          break;
        }
        pos = close + 2;
        continue;
      }

      if (starts_with(pos, "<!")) {
        const std::size_t close = skip_doctype_body(pos + 2);
        pos = close == kNpos ? document_.size() : close;
        continue;
      }

      if (starts_with(pos, "</")) {
        const std::size_t tag_begin = pos;
        TagParse close = parse_end_tag(pos);
        if (!close.ok) {
          reject_current(RejectReason::element_unclosed, tag_begin, close.recover,
                         close.detail.empty() ? "invalid end tag" : close.detail);
          pos = close.recover;
          continue;
        }
        handle_end_tag(close, tag_begin);
        pos = close.end;
        continue;
      }

      TagParse child = parse_start_tag(pos);
      if (!child.ok) {
        reject_tag(child, stack_.empty() ? "" : stack_.back()->path);
        pos = child.recover;
        continue;
      }
      attach_element(std::move(child));
      pos = child.end;
    }

    while (!stack_.empty()) {
      Node* node = stack_.back();
      stack_.pop_back();
      reject_node(node, RejectReason::element_unclosed, node->start,
                  document_.size(), "element not closed before document end");
      audit_->status = DocumentStatus::rejected;
    }

    mark_duplicate_ids(root_node_.get());
    emit_tree(root_node_.get());
    finish_audit();
  }

 private:
  bool starts_with(std::size_t pos, std::string_view needle) const {
    return pos + needle.size() <= document_.size() &&
           document_.compare(pos, needle.size(), needle) == 0;
  }

  std::uint64_t absolute(std::size_t local) const {
    return base_ + static_cast<std::uint64_t>(local);
  }

  std::size_t skip_misc(std::size_t pos) const {
    if (pos == 0 && document_.size() >= 3 &&
        static_cast<unsigned char>(document_[0]) == 0xEF &&
        static_cast<unsigned char>(document_[1]) == 0xBB &&
        static_cast<unsigned char>(document_[2]) == 0xBF) {
      pos = 3;
    }
    while (pos < document_.size()) {
      while (pos < document_.size() &&
             is_space(static_cast<unsigned char>(document_[pos]))) {
        ++pos;
      }
      if (starts_with(pos, "<?")) {
        const std::size_t close = document_.find("?>", pos + 2);
        if (close == std::string_view::npos) return document_.size();
        pos = close + 2;
        continue;
      }
      if (starts_with(pos, "<!--")) {
        const std::size_t close = document_.find("-->", pos + 4);
        if (close == std::string_view::npos) return document_.size();
        pos = close + 3;
        continue;
      }
      if (starts_with(pos, "<!")) {
        const std::size_t end = skip_doctype_body(pos + 2);
        if (end == kNpos) return document_.size();
        pos = end;
        continue;
      }
      break;
    }
    return pos;
  }

  std::size_t skip_doctype_body(std::size_t pos) const {
    int bracket_depth = 0;
    for (; pos < document_.size(); ++pos) {
      const char ch = document_[pos];
      if (ch == '[') {
        ++bracket_depth;
      } else if (ch == ']' && bracket_depth > 0) {
        --bracket_depth;
      } else if (ch == '>' && bracket_depth == 0) {
        return pos + 1;
      }
    }
    return kNpos;
  }

  std::size_t find_recovery(std::size_t tag_start,
                            std::size_t content_start) const {
    const std::size_t gt = document_.find('>', tag_start + 1);
    const std::size_t lt = document_.find('<', std::max(tag_start + 1, content_start));
    if (lt != std::string_view::npos && (gt == std::string_view::npos || lt < gt)) {
      if (lt + 1 < document_.size()) {
        const char next = document_[lt + 1];
        std::size_t length = 0;
        if (next == '/' || next == '!' || next == '?' ||
            name_start(document_, lt + 1, length)) {
          return lt;
        }
      }
    }
    if (gt == std::string_view::npos) return document_.size();
    return gt + 1;
  }

  std::size_t find_matching_close(std::size_t tag_start,
                                  std::string_view name) const {
    if (name.empty()) return kNpos;
    const std::string needle = "</" + std::string(name);
    std::size_t search = tag_start + 1;
    while (search < document_.size()) {
      const std::size_t found = document_.find(needle, search);
      if (found == std::string_view::npos) return kNpos;
      const std::size_t after = found + needle.size();
      if (after < document_.size() &&
          (document_[after] == '>' ||
           is_space(static_cast<unsigned char>(document_[after])))) {
        const std::size_t gt = document_.find('>', after);
        return gt == std::string_view::npos ? document_.size() : gt + 1;
      }
      search = found + 1;
    }
    return kNpos;
  }

  TagParse parse_start_tag(std::size_t start) const {
    TagParse out;
    out.start = start;
    std::size_t pos = start;
    if (pos >= document_.size() || document_[pos] != '<') {
      out.error = TagError::illegal_name;
      out.error_pos = pos;
      out.recover = std::min(document_.size(), pos + 1);
      out.detail = "expected '<'";
      return out;
    }
    ++pos;
    std::size_t length = 0;
    if (!name_start(document_, pos, length)) {
      out.error = TagError::illegal_name;
      out.error_pos = pos;
      const std::size_t raw_begin = pos;
      while (pos < document_.size() && !is_space(static_cast<unsigned char>(
                                           document_[pos])) &&
             document_[pos] != '>' && document_[pos] != '/') {
        ++pos;
      }
      out.name = std::string(document_.substr(raw_begin, pos - raw_begin));
      const std::size_t matching = find_matching_close(start, out.name);
      out.recover =
          matching == kNpos ? find_recovery(start, raw_begin) : matching;
      out.detail = "illegal element name";
      return out;
    }
    out.name_begin = pos;
    pos += length;
    while (pos < document_.size()) {
      if (!name_char(document_, pos, length)) break;
      pos += length;
    }
    out.name_end = pos;
    out.name.assign(document_.substr(out.name_begin,
                                     out.name_end - out.name_begin));

    std::unordered_map<std::string, bool> seen_attributes;
    while (true) {
      while (pos < document_.size() &&
             is_space(static_cast<unsigned char>(document_[pos]))) {
        ++pos;
      }
      if (pos >= document_.size()) {
        out.error = TagError::attribute_quote_unclosed;
        out.error_pos = pos;
        out.recover = document_.size();
        out.detail = "unterminated start tag";
        return out;
      }
      if (document_[pos] == '>') {
        out.ok = true;
        out.end = pos + 1;
        return out;
      }
      if (document_[pos] == '/') {
        if (pos + 1 < document_.size() && document_[pos + 1] == '>') {
          out.ok = true;
          out.self_closing = true;
          out.end = pos + 2;
          return out;
        }
        out.error = TagError::invalid_attribute;
        out.error_pos = pos;
        out.recover = find_recovery(start, pos);
        out.detail = "malformed self-closing marker";
        return out;
      }

      Attribute attribute;
      const std::size_t attr_start = pos;
      if (!name_start(document_, pos, length)) {
        out.error = TagError::invalid_attribute;
        out.error_pos = pos;
        out.recover = find_recovery(start, pos);
        out.detail = "illegal attribute name";
        return out;
      }
      const std::size_t attr_name_begin = pos;
      pos += length;
      while (pos < document_.size() && name_char(document_, pos, length)) {
        pos += length;
      }
      const std::size_t attr_name_end = pos;
      while (pos < document_.size() &&
             is_space(static_cast<unsigned char>(document_[pos]))) {
        ++pos;
      }
      if (pos >= document_.size() || document_[pos] != '=') {
        out.error = TagError::invalid_attribute;
        out.error_pos = pos;
        out.recover = find_recovery(start, pos);
        out.detail = "attribute is missing '='";
        return out;
      }
      ++pos;
      while (pos < document_.size() &&
             is_space(static_cast<unsigned char>(document_[pos]))) {
        ++pos;
      }
      if (pos >= document_.size() ||
          (document_[pos] != '"' && document_[pos] != '\'')) {
        out.error = TagError::attribute_quote_unclosed;
        out.error_pos = pos;
        out.recover = find_recovery(start, pos);
        out.detail = "attribute value quote is missing";
        return out;
      }
      const char quote = document_[pos];
      ++pos;
      const std::size_t value_begin = pos;
      while (pos < document_.size() && document_[pos] != quote) {
        ++pos;
      }
      if (pos >= document_.size()) {
        out.error = TagError::attribute_quote_unclosed;
        out.error_pos = value_begin;
        out.recover = find_recovery(start, value_begin);
        out.detail = "attribute value quote is not closed";
        return out;
      }
      const std::size_t value_end = pos;
      ++pos;
      Decoded decoded =
          decode_character_data(document_, value_begin, value_end);
      if (!decoded.ok) {
        out.error = TagError::attribute_quote_unclosed;
        out.error_pos = decoded.error_pos;
        out.recover = find_recovery(start, value_begin);
        out.detail = "invalid attribute value: " + decoded.error;
        return out;
      }
      const std::string attr_name(
          document_.substr(attr_name_begin, attr_name_end - attr_name_begin));
      if (seen_attributes[attr_name]) {
        out.error = TagError::invalid_attribute;
        out.error_pos = attr_name_begin;
        out.recover = find_recovery(start, pos);
        out.detail = "duplicate attribute name";
        return out;
      }
      seen_attributes[attr_name] = true;
      attribute.name = attr_name;
      attribute.value = std::move(decoded.value);
      attribute.name_range = {absolute(attr_name_begin), absolute(attr_name_end)};
      attribute.value_range = {absolute(value_begin), absolute(value_end)};
      attribute.range = {absolute(attr_start), absolute(pos)};
      out.attributes.push_back(std::move(attribute));
    }
  }

  TagParse parse_end_tag(std::size_t start) const {
    TagParse out;
    out.start = start;
    std::size_t pos = start + 2;
    std::size_t length = 0;
    if (!name_start(document_, pos, length)) {
      out.error = TagError::illegal_name;
      out.error_pos = pos;
      out.recover = find_recovery(start, pos);
      out.detail = "illegal closing element name";
      return out;
    }
    out.name_begin = pos;
    pos += length;
    while (pos < document_.size() && name_char(document_, pos, length)) {
      pos += length;
    }
    out.name_end = pos;
    out.name.assign(
        document_.substr(out.name_begin, out.name_end - out.name_begin));
    while (pos < document_.size() &&
           is_space(static_cast<unsigned char>(document_[pos]))) {
      ++pos;
    }
    if (pos >= document_.size() || document_[pos] != '>') {
      out.error = TagError::element_unclosed;
      out.error_pos = pos;
      out.recover = find_recovery(start, pos);
      out.detail = "malformed closing tag";
      return out;
    }
    out.ok = true;
    out.end = pos + 1;
    return out;
  }

  void handle_end_tag(const TagParse& close, std::size_t tag_begin) {
    if (stack_.empty()) {
      auto ignored = ignored_end_names_.find(close.name);
      if (ignored != ignored_end_names_.end() && ignored->second > 0) {
        --ignored->second;
        if (ignored->second == 0) ignored_end_names_.erase(ignored);
        return;
      }
      Reject reject;
      reject.doc_index = doc_index_;
      reject.ordinal = next_ordinal_++;
      reject.path = "/<stray-end:" + close.name + ">";
      reject.reason = RejectReason::element_unclosed;
      reject.stopped = {absolute(tag_begin), absolute(close.end)};
      reject.detail = "closing tag has no matching open element";
      rejects_->push_back(reject);
      audit_->reject_count++;
      audit_->reasons.push_back(reject.reason);
      return;
    }

    std::size_t match = kNpos;
    for (std::size_t i = stack_.size(); i > 0; --i) {
      if (stack_[i - 1]->name == close.name) {
        match = i - 1;
        break;
      }
    }
    if (match == kNpos) {
      auto ignored = ignored_end_names_.find(close.name);
      if (ignored != ignored_end_names_.end() && ignored->second > 0) {
        --ignored->second;
        if (ignored->second == 0) ignored_end_names_.erase(ignored);
        return;
      }
      reject_current(RejectReason::element_unclosed, tag_begin, close.end,
                     "closing tag does not match the open element");
      return;
    }
    while (stack_.size() - 1 > match) {
      Node* node = stack_.back();
      stack_.pop_back();
      reject_node(node, RejectReason::element_unclosed, tag_begin, close.end,
                  "element superseded by an ancestor closing tag");
      audit_->status = DocumentStatus::partial;
    }
    Node* target = stack_.back();
    stack_.pop_back();
    target->end_tag_start = tag_begin;
    target->end = close.end;
    if (target->children.empty() && target->text_segments.empty()) {
      target->empty = true;
    }
  }

  void attach_element(TagParse child) {
    std::unique_ptr<Node> node = std::make_unique<Node>();
    node->name = child.name;
    node->ordinal = next_ordinal_++;
    node->start = child.start;
    node->content_start = child.end;
    node->self_closing = child.self_closing;
    node->attributes = std::move(child.attributes);
    node->end = child.end;
    read_identity(node.get());

    if (stack_.empty()) {
      if (!root_node_) {
        root_node_ = std::move(node);
        node = nullptr;
      } else {
        return;
      }
    } else {
      Node* parent = stack_.back();
      node->parent = parent;
      node->parent_path = parent->path;
      const std::uint64_t ordinal = ++parent->child_counts[node->name];
      node->path = parent->path + "/" + node->name + "[" +
                   std::to_string(ordinal) + "]";
      Node* raw = node.get();
      parent->children.push_back(std::move(node));
      node = nullptr;
      if (!child.self_closing) {
        stack_.push_back(raw);
      } else {
        raw->empty = true;
      }
      return;
    }

    if (!root_node_) return;
    if (root_node_->self_closing) {
      root_node_->empty = true;
    } else {
      stack_.push_back(root_node_.get());
    }
  }

  void append_text(std::size_t begin, std::size_t end) {
    if (begin >= end || stack_.empty()) return;
    Decoded decoded = decode_character_data(document_, begin, end);
    TextSegment segment;
    segment.range = {absolute(begin), absolute(end)};
    if (decoded.ok) {
      segment.content = std::move(decoded.value);
    } else {
      reject_current(RejectReason::illegal_text_character, decoded.error_pos,
                     decoded.error_pos + 1, decoded.error);
      segment.content.assign(document_.substr(begin, end - begin));
    }
    Node* top = stack_.back();
    if (top->children.empty()) {
      segment.category = TextCategory::element_text;
      top->text_segments.push_back(std::move(segment));
    } else {
      segment.category = TextCategory::tail_text;
      top->children.back()->tail_segments.push_back(std::move(segment));
    }
  }

  void append_segment(TextSegment segment) {
    if (stack_.empty()) return;
    Node* top = stack_.back();
    if (top->children.empty()) {
      if (segment.category != TextCategory::comment) {
        segment.category = TextCategory::element_text;
      }
      top->text_segments.push_back(std::move(segment));
    } else {
      if (segment.category != TextCategory::comment &&
          segment.category != TextCategory::cdata) {
        segment.category = TextCategory::tail_text;
      }
      if (segment.category == TextCategory::cdata) {
        segment.category = TextCategory::tail_text;
        segment.cdata = true;
      }
      top->children.back()->tail_segments.push_back(std::move(segment));
    }
  }

  void read_identity(Node* node) const {
    for (const Attribute& attribute : node->attributes) {
      if (attribute.name == options_.id_attribute) {
        node->id = attribute.value;
        node->has_id = true;
        break;
      }
    }
  }

  void reject_tag(const TagParse& tag, const std::string& parent_path) {
    Reject reject;
    reject.doc_index = doc_index_;
    reject.ordinal = next_ordinal_++;
    const std::string attempted =
        tag.name.empty() ? ("<invalid@" + std::to_string(tag.start) + ">")
                         : (tag.name + "[1]");
    if (parent_path.empty()) {
      reject.path = "/" + attempted;
    } else {
      reject.path = parent_path + "/" + attempted;
    }
    reject.reason = reason_for_tag(tag.error);
    reject.stopped = {absolute(tag.start), absolute(tag.recover)};
    reject.detail = tag.detail.empty() ? "invalid element syntax" : tag.detail;
    rejects_->push_back(reject);
    if (!tag.name.empty()) ++ignored_end_names_[tag.name];
    audit_->rejected_element_count++;
    audit_->reject_count++;
    audit_->reasons.push_back(reject.reason);
    if (reject.stopped.end > reject.stopped.begin) {
      audit_->status =
          audit_->status == DocumentStatus::rejected ? DocumentStatus::rejected
                                                     : DocumentStatus::partial;
    }
  }

  static RejectReason reason_for_tag(TagError error) {
    switch (error) {
      case TagError::illegal_name:
        return RejectReason::illegal_element_name;
      case TagError::attribute_quote_unclosed:
      case TagError::invalid_attribute:
        return RejectReason::attribute_quote_unclosed;
      default:
        return RejectReason::element_unclosed;
    }
  }

  void reject_current(RejectReason reason, std::size_t begin, std::size_t end,
                      const std::string& detail) {
    if (stack_.empty()) {
      reject_document(reason, begin, detail);
      return;
    }
    Node* node = stack_.back();
    if (node->rejected) return;
    reject_node(node, reason, begin, end, detail);
    if (node == root_node_.get()) {
      audit_->status = DocumentStatus::rejected;
    } else {
      audit_->status = DocumentStatus::partial;
    }
  }

  void reject_node(Node* node, RejectReason reason, std::size_t begin,
                   std::size_t end, const std::string& detail) {
    if (!node->rejected) {
      node->rejected = true;
      audit_->rejected_element_count++;
    }
    Reject reject;
    reject.doc_index = doc_index_;
    reject.ordinal = node->ordinal;
    reject.path = node->path;
    reject.reason = reason;
    reject.stopped = {absolute(std::min(begin, document_.size())),
                      absolute(std::min(end, document_.size()))};
    reject.detail = detail;
    rejects_->push_back(reject);
    audit_->reject_count++;
    audit_->reasons.push_back(reason);
  }

  void reject_document(RejectReason reason, std::size_t position,
                       const std::string& detail) {
    Reject reject;
    reject.doc_index = doc_index_;
    reject.ordinal = next_ordinal_++;
    reject.path = "/<document>";
    reject.reason = reason;
    const std::size_t end = std::min(document_.size(), position + 1);
    reject.stopped = {absolute(std::min(position, document_.size())),
                      absolute(end)};
    reject.detail = detail;
    rejects_->push_back(reject);
    audit_->reject_count++;
    audit_->reasons.push_back(reason);
    audit_->status = DocumentStatus::rejected;
  }

  void mark_duplicate_ids(Node* node) {
    if (!node) return;
    if (!node->rejected && node->has_id) {
      id_map_[node->id].push_back(node);
    }
    for (const auto& child : node->children) {
      mark_duplicate_ids(child.get());
    }
  }

  void finalize_duplicate_ids() {
    for (auto& entry : id_map_) {
      if (entry.second.size() <= 1) continue;
      std::uint32_t occurrence = 0;
      for (Node* node : entry.second) {
        node->duplicate_id = true;
        node->id_occurrence = ++occurrence;
      }
    }
  }

  void emit_tree(Node* node) {
    if (!node) return;
    finalize_duplicate_ids();
    emit_node(node);
  }

  void emit_node(Node* node) {
    if (node->rejected) return;
    Element element;
    element.doc_index = doc_index_;
    element.ordinal = node->ordinal;
    element.path = node->path;
    element.parent_path = node->parent_path;
    element.name = node->name;
    element.id = node->id;
    element.has_id = node->has_id;
    element.duplicate_id = node->duplicate_id;
    element.id_occurrence = node->id_occurrence;
    element.self_closing = node->self_closing;
    element.empty = node->empty ||
                    (node->children.empty() && node->text_segments.empty() &&
                     node->tail_segments.empty());
    element.range = {absolute(node->start), absolute(node->end)};
    element.start_tag_range = {absolute(node->start),
                               absolute(node->content_start)};
    if (node->end_tag_start != 0) {
      element.end_tag_range = {absolute(node->end_tag_start),
                               absolute(node->end)};
    }
    for (Attribute attribute : node->attributes) {
      element.attributes.push_back(std::move(attribute));
    }
    element.text_segments = node->text_segments;
    element.tail_segments = node->tail_segments;
    element.text = concatenate_segments(element.text_segments);
    element.tail = concatenate_segments(element.tail_segments);
    segment_bounds(element.text_segments,
                   {absolute(node->content_start),
                    absolute(node->end_tag_start == 0 ? node->end
                                                      : node->end_tag_start)},
                   element.text_range);
    segment_bounds(element.tail_segments, {element.range.end, element.range.end},
                   element.tail_range);
    audit_->element_count++;
    elements_->push_back(std::move(element));
    for (const auto& child : node->children) {
      emit_node(child.get());
    }
  }

  void finish_audit() {
    audit_->root_only = audit_->element_count == 1;
    if (audit_->status == DocumentStatus::complete && audit_->reject_count > 0) {
      audit_->status = DocumentStatus::partial;
    }
    if (audit_->status == DocumentStatus::partial) {
      bool has_element_rejection = false;
      for (const Reject& reject : *rejects_) {
        if (reject.doc_index == doc_index_) {
          has_element_rejection = true;
          break;
        }
      }
      if (!has_element_rejection) audit_->status = DocumentStatus::complete;
    }
    next_ordinal_ = next_ordinal_;
  }

  std::string_view document_;
  std::uint64_t base_;
  std::uint64_t doc_index_;
  const ParseOptions& options_;
  std::uint64_t& next_ordinal_;
  std::vector<Element>* elements_ = nullptr;
  std::vector<Reject>* rejects_ = nullptr;
  DocumentAudit* audit_ = nullptr;
  std::unique_ptr<Node> root_node_;
  std::vector<Node*> stack_;
  std::unordered_map<std::string, std::vector<Node*>> id_map_;
  std::unordered_map<std::string, std::uint64_t> ignored_end_names_;
};

}  // namespace

const char* to_string(TextCategory category) noexcept {
  switch (category) {
    case TextCategory::element_text:
      return "element_text";
    case TextCategory::tail_text:
      return "tail_text";
    case TextCategory::cdata:
      return "cdata";
    case TextCategory::comment:
      return "comment";
  }
  return "unknown";
}

const char* to_string(RejectReason reason) noexcept {
  switch (reason) {
    case RejectReason::attribute_quote_unclosed:
      return "attribute_quote_unclosed";
    case RejectReason::illegal_element_name:
      return "illegal_element_name";
    case RejectReason::illegal_text_character:
      return "illegal_text_character";
    case RejectReason::element_unclosed:
      return "element_unclosed";
  }
  return "unknown";
}

const char* to_string(DocumentStatus status) noexcept {
  switch (status) {
    case DocumentStatus::complete:
      return "complete";
    case DocumentStatus::partial:
      return "partial";
    case DocumentStatus::rejected:
      return "rejected";
  }
  return "unknown";
}

struct StreamParser::Impl {
  Impl(Callbacks cb, ParseOptions opts)
      : callbacks(std::move(cb)), options(std::move(opts)) {}

  void feed(std::string_view chunk) {
    if (finished) {
      throw std::logic_error("StreamParser::feed called after finish()");
    }
    bytes_fed += chunk.size();
    document_buffer.append(chunk.data(), chunk.size());
    drain_complete_documents();
  }

  void drain_complete_documents() {
    while (true) {
      const std::size_t boundary = scanner.scan(document_buffer, scan_pos);
      if (boundary == kNpos) {
        scan_pos = scanner.resume();
        return;
      }
      if (boundary == 0) {
        scanner.reset();
        scan_pos = 0;
        return;
      }
      finish_document(document_buffer.substr(0, boundary));
      document_buffer.erase(0, boundary);
      document_base += boundary;
      scan_pos = 0;
      scanner.reset();
    }
  }

  void finish_document(std::string_view document) {
    ++documents_seen;
    std::vector<Element> elements;
    std::vector<Reject> rejects;
    DocumentAudit audit;
    DocumentParser parser(document, document_base, documents_seen, options,
                          next_ordinal);
    parser.parse(&elements, &rejects, &audit);
    audit.resume_doc_index = 0;
    audit.resume_path.clear();
    if (!elements.empty()) {
      first_element_paths[documents_seen] = elements.front().path;
    }
    for (const Element& element : elements) {
      if (callbacks.on_element) callbacks.on_element(element);
    }
    for (const Reject& reject : rejects) {
      all_rejects.push_back(reject);
      if (callbacks.on_reject) callbacks.on_reject(reject);
    }
    audits.push_back(audit);
    if (callbacks.on_document) callbacks.on_document(audit);
  }

  void finish() {
    if (finished) return;
    finished = true;
    const std::vector<Pending> last_pending =
        scanner.pending(documents_seen + 1, document_base,
                        document_base + document_buffer.size());
    if (!document_buffer.empty() && contains_non_space(document_buffer)) {
      finish_document(document_buffer);
      document_buffer.clear();
      scan_pos = 0;
      scanner.reset();
    }
    final_pending = last_pending;
    resolve_resume_fields();
  }

  static bool contains_non_space(std::string_view text) {
    for (unsigned char ch : text) {
      if (!is_space(ch)) return true;
    }
    return false;
  }

  void resolve_resume_fields() {
    std::vector<std::uint64_t> next_doc(audits.size(), 0);
    std::vector<std::string> next_path(audits.size());
    std::uint64_t found_doc = 0;
    std::string found_path;
    for (std::size_t i = audits.size(); i > 0; --i) {
      next_doc[i - 1] = found_doc;
      next_path[i - 1] = found_path;
      const std::uint64_t doc = audits[i - 1].doc_index;
      auto it = first_element_paths.find(doc);
      if (it != first_element_paths.end()) {
        found_doc = doc;
        found_path = it->second;
      }
    }
    for (std::size_t i = 0; i < audits.size(); ++i) {
      audits[i].resume_doc_index = next_doc[i];
      audits[i].resume_path = next_path[i];
    }
  }

  Callbacks callbacks;
  ParseOptions options;
  FrameScanner scanner;
  std::string document_buffer;
  std::size_t scan_pos = 0;
  std::uint64_t document_base = 0;
  std::uint64_t bytes_fed = 0;
  std::uint64_t documents_seen = 0;
  std::uint64_t next_ordinal = 1;
  bool finished = false;
  std::vector<DocumentAudit> audits;
  std::vector<Reject> all_rejects;
  std::vector<Pending> final_pending;
  std::map<std::uint64_t, std::string> first_element_paths;
};

StreamParser::StreamParser(Callbacks callbacks, ParseOptions options)
    : impl_(std::make_unique<Impl>(std::move(callbacks), std::move(options))) {}

StreamParser::~StreamParser() = default;
StreamParser::StreamParser(StreamParser&&) noexcept = default;
StreamParser& StreamParser::operator=(StreamParser&&) noexcept = default;

void StreamParser::feed(std::string_view chunk) { impl_->feed(chunk); }

void StreamParser::finish() { impl_->finish(); }

std::uint64_t StreamParser::bytes_fed() const noexcept { return impl_->bytes_fed; }

bool StreamParser::finished() const noexcept { return impl_->finished; }

std::vector<Pending> StreamParser::pending() const {
  if (impl_->finished) return impl_->final_pending;
  return impl_->scanner.pending(impl_->documents_seen + 1,
                                impl_->document_base,
                                impl_->document_base +
                                    impl_->document_buffer.size());
}

const std::vector<DocumentAudit>& StreamParser::documents() const {
  return impl_->audits;
}

const std::vector<Reject>& StreamParser::rejects() const {
  return impl_->all_rejects;
}

ParseResult parse_stream(std::string_view bytes, std::size_t chunk_size,
                         ParseOptions options) {
  ParseResult result;
  StreamParser parser(
      {
          [&result](const Element& element) {
            result.elements.push_back(element);
          },
          [&result](const Reject& reject) {
            result.rejects.push_back(reject);
          },
          [](const DocumentAudit&) {},
      },
      std::move(options));
  if (chunk_size == 0) chunk_size = 64 * 1024;
  for (std::size_t offset = 0; offset < bytes.size();) {
    const std::size_t length = std::min(chunk_size, bytes.size() - offset);
    parser.feed(bytes.substr(offset, length));
    offset += length;
  }
  parser.finish();
  result.documents = parser.documents();
  result.final_pending = parser.pending();
  result.bytes_fed = parser.bytes_fed();
  return result;
}

}  // namespace gsb
