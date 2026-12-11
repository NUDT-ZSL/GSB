#include "cnnet/parser.hpp"

#include <expat.h>

#include <algorithm>
#include <array>
#include <chrono>
#include <cctype>
#include <cerrno>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <limits>
#include <sstream>
#include <string>
#include <unordered_map>
#include <unordered_set>
#include <utility>
#include <vector>

namespace cnnet {

namespace {

constexpr char kNamespaceSeparator = '\x1f';
constexpr std::size_t kDeclarationHoldback = 6;

bool is_ascii_space(unsigned char ch) {
  return ch == ' ' || ch == '\t' || ch == '\r' || ch == '\n' ||
         ch == '\f' || ch == '\v';
}

bool is_name_byte(unsigned char ch) {
  return ch == ':' || ch == '_' || ch == '-' || ch == '.' ||
         (ch >= '0' && ch <= '9') || (ch >= 'A' && ch <= 'Z') ||
         (ch >= 'a' && ch <= 'z') || ch >= 0x80U;
}

std::uint64_t current_rss_from_status() {
  std::ifstream status("/proc/self/status");
  std::string line;
  while (std::getline(status, line)) {
    if (line.rfind("VmHWM:", 0) == 0) {
      const char* p = line.c_str() + 6;
      while (*p != '\0' && !std::isdigit(static_cast<unsigned char>(*p))) ++p;
      return std::strtoull(p, nullptr, 10);
    }
  }
  return 0;
}

ElementIdentity identity_from_expat(const char* expanded) {
  ElementIdentity result;
  const std::string_view value = expanded == nullptr ? "" : expanded;
  const std::size_t first = value.find(kNamespaceSeparator);
  if (first == std::string_view::npos) {
    result.local_name = std::string(value);
  } else {
    result.namespace_uri = std::string(value.substr(0, first));
    const std::size_t second = value.find(kNamespaceSeparator, first + 1);
    if (second == std::string_view::npos) {
      result.local_name = std::string(value.substr(first + 1));
    } else {
      result.local_name =
          std::string(value.substr(first + 1, second - first - 1));
      result.prefix = std::string(value.substr(second + 1));
    }
  }
  if (result.local_name.empty()) {
    result.local_name = std::string(value);
  }
  result.qname = result.prefix.empty()
                     ? result.local_name
                     : result.prefix + ":" + result.local_name;
  result.canonical_name =
      result.namespace_uri.empty()
          ? result.local_name
          : "{" + result.namespace_uri + "}" + result.local_name;
  return result;
}

Range scan_tag_range(std::string_view source, std::size_t begin) {
  if (begin >= source.size() || source[begin] != '<') {
    return {begin, begin};
  }
  char quote = '\0';
  for (std::size_t i = begin + 1; i < source.size(); ++i) {
    const char ch = source[i];
    if (quote != '\0') {
      if (ch == quote) quote = '\0';
      continue;
    }
    if (ch == '\'' || ch == '"') {
      quote = ch;
    } else if (ch == '>') {
      return {begin, i + 1};
    }
  }
  return {begin, source.size()};
}

Range event_range(std::string_view source, long index, int count) {
  if (index < 0) return {0, 0};
  const std::size_t begin = static_cast<std::size_t>(index);
  if (count > 0) {
    const std::size_t end = begin + static_cast<std::size_t>(count);
    if (end <= source.size()) return {begin, end};
  }
  return scan_tag_range(source, begin);
}

bool is_trim_space(unsigned char ch) { return is_ascii_space(ch); }

std::size_t trim_right(std::string_view bytes, std::size_t end) {
  while (end > 0 &&
         is_trim_space(static_cast<unsigned char>(bytes[end - 1]))) {
    --end;
  }
  return end;
}

bool is_declaration_at(std::string_view bytes, std::size_t pos) {
  if (pos + 5 > bytes.size()) return false;
  if (bytes.substr(pos, 5) != "<?xml") return false;
  if (pos > 0 && bytes[pos - 1] != '\n' && bytes[pos - 1] != '\r') {
    return false;
  }
  if (pos + 5 == bytes.size()) return false;
  const unsigned char next = static_cast<unsigned char>(bytes[pos + 5]);
  return is_ascii_space(next) || next == '?';
}

std::size_t find_next_declaration(std::string_view bytes, std::size_t from) {
  if (bytes.size() < 6) return std::string_view::npos;
  const std::size_t last = bytes.size() - 6;
  for (std::size_t pos = std::max<std::size_t>(from, 1); pos <= last; ++pos) {
    if (bytes[pos] != '<') continue;
    if (is_declaration_at(bytes, pos)) return pos;
  }
  return std::string_view::npos;
}

bool has_suffix(std::string_view value, std::string_view suffix) {
  return value.size() >= suffix.size() &&
         value.substr(value.size() - suffix.size()) == suffix;
}

const Attribute* find_attribute(
    const ElementRecord& element,
    std::initializer_list<std::string_view> names) {
  for (const auto& attr : element.attributes) {
    for (const auto& name : names) {
      if (attr.local_name == name || attr.qname == name) return &attr;
    }
  }
  return nullptr;
}

std::string attribute_value(const ElementRecord& element,
                            std::initializer_list<std::string_view> names) {
  const Attribute* attr = find_attribute(element, names);
  return attr == nullptr ? std::string() : attr->value;
}

bool is_control_namespace(std::string_view uri) {
  return uri == "urn:gsb:control:network";
}

bool is_point_name(std::string_view local) {
  return local == "controlPoint" || local == "point" || local == "控制点";
}

bool is_edge_name(std::string_view local) {
  return local == "edge" || local == "measurementEdge" || local == "连边" ||
         local == "测量连边";
}

std::string format_open_path(const std::string& parent,
                             const std::string& canonical,
                             std::uint64_t occurrence) {
  std::string result;
  result.reserve(parent.size() + canonical.size() + 20);
  result += parent;
  result.push_back('/');
  result += canonical;
  result.push_back('[');
  result += std::to_string(occurrence);
  result.push_back(']');
  return result;
}

std::string rejection_reason(XML_Error code) {
  switch (code) {
    case XML_ERROR_UNCLOSED_TOKEN:
    case XML_ERROR_PARTIAL_CHAR:
    case XML_ERROR_NO_ELEMENTS:
    case XML_ERROR_UNCLOSED_CDATA_SECTION:
      return "truncated_document";
    case XML_ERROR_TAG_MISMATCH:
      return "end_tag_mismatch";
    case XML_ERROR_UNDEFINED_ENTITY:
    case XML_ERROR_RECURSIVE_ENTITY_REF:
    case XML_ERROR_BAD_CHAR_REF:
    case XML_ERROR_BINARY_ENTITY_REF:
      return "entity_reference_error";
    case XML_ERROR_JUNK_AFTER_DOC_ELEMENT:
      return "junk_after_document";
    case XML_ERROR_INVALID_TOKEN:
    case XML_ERROR_UNBOUND_PREFIX:
      return "invalid_xml_token";
    case XML_ERROR_ABORTED:
      return "parser_aborted";
    default:
      return "xml_parse_error";
  }
}

std::string expected_for_kind(const std::string& kind) {
  if (kind == "tag_name" || kind == "attr_name") return "name-terminator";
  if (kind == "attr_value") return "matching-quote";
  if (kind == "entity_ref") return "semicolon";
  if (kind == "utf8_char") return "utf8-continuation";
  if (kind == "comment") return "-->";
  if (kind == "cdata") return "]]>";
  if (kind == "pi") return "?>";
  if (kind == "doctype") return ">";
  return "delimiter";
}

struct Utf8Fragment {
  bool found = false;
  std::size_t begin = 0;
};

Utf8Fragment incomplete_utf8_at_end(std::string_view bytes) {
  Utf8Fragment result;
  if (bytes.empty()) return result;
  const std::size_t limit = std::min<std::size_t>(4, bytes.size());
  for (std::size_t back = 1; back <= limit; ++back) {
    const std::size_t pos = bytes.size() - back;
    const unsigned char lead = static_cast<unsigned char>(bytes[pos]);
    if ((lead & 0xC0U) == 0x80U) continue;
    std::size_t expected = 0;
    if ((lead & 0xE0U) == 0xC0U) {
      expected = 2;
    } else if ((lead & 0xF0U) == 0xE0U) {
      expected = 3;
    } else if ((lead & 0xF8U) == 0xF0U) {
      expected = 4;
    } else {
      return result;
    }
    if (bytes.size() - pos >= expected) return result;
    for (std::size_t i = pos + 1; i < bytes.size(); ++i) {
      if ((static_cast<unsigned char>(bytes[i]) & 0xC0U) != 0x80U) {
        return result;
      }
    }
    result.found = true;
    result.begin = pos;
    return result;
  }
  return result;
}

class PendingTracker {
 public:
  PendingTracker(PendingSummary& summary, std::size_t pair_limit)
      : summary_(summary), pair_limit_(pair_limit) {}

  void scan(std::string_view bytes, std::uint64_t absolute_begin) {
    for (std::size_t i = 0; i < bytes.size(); ++i) {
      consume(static_cast<unsigned char>(bytes[i]), absolute_begin + i);
    }
  }

  void boundary(std::uint64_t absolute_offset) {
    ++summary_.boundaries;
    std::vector<FragmentView> current;
    add_view(current, "tag_name", tag_name_start_, absolute_offset);
    add_view(current, "attr_name", attr_name_start_, absolute_offset);
    add_view(current, "attr_value", attr_value_start_, absolute_offset);
    add_view(current, "entity_ref", entity_start_, absolute_offset);
    add_view(current, "comment", comment_start_, absolute_offset);
    add_view(current, "cdata", cdata_start_, absolute_offset);
    add_view(current, "pi", pi_start_, absolute_offset);
    add_view(current, "doctype", doctype_start_, absolute_offset);

    const auto utf8 = incomplete_utf8_at_end(recent_);
    if (utf8.found) {
      FragmentView view;
      view.kind = "utf8_char";
      view.start = absolute_offset - (recent_.size() - utf8.begin);
      view.end = absolute_offset;
      current.push_back(view);
    }

    std::unordered_set<std::string> current_ids;
    current_ids.reserve(current.size() * 2 + 2);
    for (const auto& view : current) {
      const std::string id = make_id(view.kind, view.start);
      current_ids.insert(id);
      auto found = active_index_.find(id);
      if (found == active_index_.end()) {
        ActiveRecord record;
        record.kind = view.kind;
        record.start = view.start;
        record.end = absolute_offset;
        record.pair_index = std::numeric_limits<std::size_t>::max();
        if (summary_.pairs.size() < pair_limit_) {
          PendingPair pair;
          pair.id = id;
          pair.kind = view.kind;
          pair.opened_range = {view.start, absolute_offset};
          pair.closed_range = {view.start, absolute_offset};
          pair.expected = expected_for_kind(view.kind);
          record.pair_index = summary_.pairs.size();
          summary_.pairs.push_back(std::move(pair));
        } else {
          summary_.pairs_truncated = true;
        }
        active_index_.emplace(id, std::move(record));
        ++summary_.opened;
      } else {
        found->second.end = absolute_offset;
        if (found->second.pair_index !=
            std::numeric_limits<std::size_t>::max()) {
          PendingPair& pair = summary_.pairs[found->second.pair_index];
          pair.closed_range.end = absolute_offset;
          if (pair.resolved) ++summary_.duplicate_finalizations;
        }
      }
    }

    for (const std::string& id : previous_ids_) {
      if (current_ids.find(id) != current_ids.end()) continue;
      auto found = active_index_.find(id);
      if (found == active_index_.end()) {
        ++summary_.lost;
        continue;
      }
      if (found->second.pair_index !=
          std::numeric_limits<std::size_t>::max()) {
        PendingPair& pair = summary_.pairs[found->second.pair_index];
        if (!pair.resolved) {
          pair.resolved = true;
          pair.closed_range.end = absolute_offset;
        } else {
          ++summary_.duplicate_finalizations;
        }
      }
      ++summary_.resolved;
      active_index_.erase(found);
    }
    previous_ids_ = std::move(current_ids);
    active_.clear();
    for (const auto& entry : active_index_) {
      PendingFragment fragment;
      fragment.id = entry.first;
      fragment.kind = entry.second.kind;
      fragment.range = {entry.second.start, entry.second.end};
      fragment.expected = expected_for_kind(entry.second.kind);
      active_.push_back(std::move(fragment));
    }
    std::sort(active_.begin(), active_.end(),
              [](const PendingFragment& a, const PendingFragment& b) {
                return a.id < b.id;
              });
  }

  void finish(std::uint64_t absolute_end) {
    boundary(absolute_end);
    for (const auto& entry : active_index_) {
      PendingFragment fragment;
      fragment.id = entry.first;
      fragment.kind = entry.second.kind;
      fragment.range = {entry.second.start, entry.second.end};
      fragment.expected = expected_for_kind(entry.second.kind);
      summary_.unresolved_at_eof.push_back(std::move(fragment));
    }
    std::sort(summary_.unresolved_at_eof.begin(),
              summary_.unresolved_at_eof.end(),
              [](const PendingFragment& a, const PendingFragment& b) {
                return a.id < b.id;
              });
    summary_.unresolved = summary_.unresolved_at_eof.size();
  }

  const std::vector<PendingFragment>& active() const { return active_; }

 private:
  struct FragmentView {
    std::string kind;
    std::uint64_t start = 0;
    std::uint64_t end = 0;
  };

  struct ActiveRecord {
    std::string kind;
    std::uint64_t start = 0;
    std::uint64_t end = 0;
    std::size_t pair_index = std::numeric_limits<std::size_t>::max();
  };

  enum class State {
    Text,
    AfterLt,
    Bang,
    TagName,
    InTag,
    AttrName,
    AfterAttrName,
    BeforeAttrValue,
    AttrValueDouble,
    AttrValueSingle,
    AfterAttrValue,
    EndTagName,
    Comment,
    Cdata,
    Pi,
    Doctype,
    Entity
  };

  static std::string make_id(const std::string& kind, std::uint64_t start) {
    return "P-" + kind + "-" + std::to_string(start);
  }

  static void add_view(std::vector<FragmentView>& out, const char* kind,
                       std::uint64_t start, std::uint64_t end) {
    if (start == std::numeric_limits<std::uint64_t>::max()) return;
    FragmentView view;
    view.kind = kind;
    view.start = start;
    view.end = end;
    out.push_back(std::move(view));
  }

  void reset_token_starts() {
    tag_name_start_ = std::numeric_limits<std::uint64_t>::max();
    attr_name_start_ = std::numeric_limits<std::uint64_t>::max();
    attr_value_start_ = std::numeric_limits<std::uint64_t>::max();
    entity_start_ = std::numeric_limits<std::uint64_t>::max();
    comment_start_ = std::numeric_limits<std::uint64_t>::max();
    cdata_start_ = std::numeric_limits<std::uint64_t>::max();
    pi_start_ = std::numeric_limits<std::uint64_t>::max();
    doctype_start_ = std::numeric_limits<std::uint64_t>::max();
  }

  void leave_entity() {
    entity_start_ = std::numeric_limits<std::uint64_t>::max();
    state_ = in_attr_value_ ? (attr_quote_ == '"' ? State::AttrValueDouble
                                                   : State::AttrValueSingle)
                            : State::Text;
  }

  void consume(unsigned char ch, std::uint64_t offset) {
    recent_.push_back(static_cast<char>(ch));
    if (recent_.size() > 8) recent_.erase(0, recent_.size() - 8);

    if (state_ == State::Entity) {
      if (ch == ';') {
        entity_start_ = std::numeric_limits<std::uint64_t>::max();
        state_ = in_attr_value_
                     ? (attr_quote_ == '"' ? State::AttrValueDouble
                                            : State::AttrValueSingle)
                     : State::Text;
      } else if (ch == '<' || ch == '>' || is_ascii_space(ch)) {
        entity_start_ = std::numeric_limits<std::uint64_t>::max();
        state_ = in_attr_value_
                     ? (attr_quote_ == '"' ? State::AttrValueDouble
                                            : State::AttrValueSingle)
                     : State::Text;
        --offset;
        (void)offset;
      }
      return;
    }

    if (state_ == State::Comment) {
      if (has_suffix(recent_, "-->")) {
        comment_start_ = std::numeric_limits<std::uint64_t>::max();
        state_ = State::Text;
      }
      return;
    }
    if (state_ == State::Cdata) {
      if (has_suffix(recent_, "]]>")) {
        cdata_start_ = std::numeric_limits<std::uint64_t>::max();
        state_ = State::Text;
      }
      return;
    }
    if (state_ == State::Pi) {
      if (has_suffix(recent_, "?>")) {
        pi_start_ = std::numeric_limits<std::uint64_t>::max();
        state_ = State::Text;
      }
      return;
    }
    if (state_ == State::Doctype) {
      if (ch == '>') {
        doctype_start_ = std::numeric_limits<std::uint64_t>::max();
        state_ = State::Text;
      }
      return;
    }

    switch (state_) {
      case State::Text:
        if (ch == '<') {
          state_ = State::AfterLt;
          bang_count_ = 0;
        } else if (ch == '&') {
          state_ = State::Entity;
          entity_start_ = offset;
          in_attr_value_ = false;
        }
        break;
      case State::AfterLt:
        if (ch == '/') {
          state_ = State::EndTagName;
          tag_name_start_ = offset + 1;
        } else if (ch == '?') {
          state_ = State::Pi;
          pi_start_ = offset - 1;
        } else if (ch == '!') {
          state_ = State::Bang;
          bang_count_ = 1;
          bang_start_ = offset - 1;
        } else if (is_name_byte(ch)) {
          state_ = State::TagName;
          tag_name_start_ = offset;
        } else {
          state_ = State::Text;
        }
        break;
      case State::Bang:
        ++bang_count_;
        if (bang_count_ == 4 && recent_.size() >= 4 &&
            recent_.substr(recent_.size() - 4) == "<!--") {
          state_ = State::Comment;
          comment_start_ = bang_start_;
        } else if (recent_.size() >= 9 &&
                   recent_.substr(recent_.size() - 9) == "<![CDATA[") {
          state_ = State::Cdata;
          cdata_start_ = bang_start_;
        } else if (bang_count_ > 9) {
          state_ = State::Doctype;
          doctype_start_ = bang_start_;
        }
        break;
      case State::TagName:
        if (ch == '>' || ch == '/' || is_ascii_space(ch)) {
          tag_name_start_ = std::numeric_limits<std::uint64_t>::max();
          state_ = ch == '>' ? State::Text : State::InTag;
        }
        break;
      case State::InTag:
        if (ch == '>') {
          state_ = State::Text;
        } else if (ch == '/') {
          // Stay in the tag; a following '>' closes it.
        } else if (is_ascii_space(ch)) {
          // Separator.
        } else if (is_name_byte(ch)) {
          state_ = State::AttrName;
          attr_name_start_ = offset;
        }
        break;
      case State::AttrName:
        if (ch == '=') {
          attr_name_start_ = std::numeric_limits<std::uint64_t>::max();
          state_ = State::BeforeAttrValue;
        } else if (is_ascii_space(ch)) {
          attr_name_start_ = std::numeric_limits<std::uint64_t>::max();
          state_ = State::AfterAttrName;
        } else if (ch == '>') {
          attr_name_start_ = std::numeric_limits<std::uint64_t>::max();
          state_ = State::Text;
        }
        break;
      case State::AfterAttrName:
        if (ch == '=') {
          state_ = State::BeforeAttrValue;
        } else if (ch == '>') {
          state_ = State::Text;
        } else if (is_name_byte(ch) && !is_ascii_space(ch)) {
          state_ = State::AttrName;
          attr_name_start_ = offset;
        }
        break;
      case State::BeforeAttrValue:
        if (ch == '"' || ch == '\'') {
          attr_quote_ = static_cast<char>(ch);
          attr_value_start_ = offset + 1;
          in_attr_value_ = true;
          state_ = ch == '"' ? State::AttrValueDouble : State::AttrValueSingle;
        } else if (!is_ascii_space(ch)) {
          attr_value_start_ = offset;
          in_attr_value_ = true;
          state_ = State::AfterAttrValue;
        }
        break;
      case State::AttrValueDouble:
        if (ch == '&') {
          state_ = State::Entity;
          entity_start_ = offset;
          in_attr_value_ = true;
        } else if (ch == '"') {
          attr_value_start_ = std::numeric_limits<std::uint64_t>::max();
          in_attr_value_ = false;
          state_ = State::AfterAttrValue;
        }
        break;
      case State::AttrValueSingle:
        if (ch == '&') {
          state_ = State::Entity;
          entity_start_ = offset;
          in_attr_value_ = true;
        } else if (ch == '\'') {
          attr_value_start_ = std::numeric_limits<std::uint64_t>::max();
          in_attr_value_ = false;
          state_ = State::AfterAttrValue;
        }
        break;
      case State::AfterAttrValue:
        if (ch == '>') {
          state_ = State::Text;
        } else if (!is_ascii_space(ch)) {
          state_ = State::AttrName;
          attr_name_start_ = offset;
        }
        break;
      case State::EndTagName:
        if (ch == '>') {
          tag_name_start_ = std::numeric_limits<std::uint64_t>::max();
          state_ = State::Text;
        } else if (is_ascii_space(ch)) {
          tag_name_start_ = std::numeric_limits<std::uint64_t>::max();
          state_ = State::InTag;
        }
        break;
      case State::Entity:
      case State::Comment:
      case State::Cdata:
      case State::Pi:
      case State::Doctype:
        break;
    }
  }

  PendingSummary& summary_;
  std::size_t pair_limit_;
  State state_ = State::Text;
  bool in_attr_value_ = false;
  char attr_quote_ = '"';
  std::string recent_;
  std::uint64_t tag_name_start_ = std::numeric_limits<std::uint64_t>::max();
  std::uint64_t attr_name_start_ = std::numeric_limits<std::uint64_t>::max();
  std::uint64_t attr_value_start_ = std::numeric_limits<std::uint64_t>::max();
  std::uint64_t entity_start_ = std::numeric_limits<std::uint64_t>::max();
  std::uint64_t comment_start_ = std::numeric_limits<std::uint64_t>::max();
  std::uint64_t cdata_start_ = std::numeric_limits<std::uint64_t>::max();
  std::uint64_t pi_start_ = std::numeric_limits<std::uint64_t>::max();
  std::uint64_t doctype_start_ = std::numeric_limits<std::uint64_t>::max();
  std::uint64_t bang_start_ = std::numeric_limits<std::uint64_t>::max();
  int bang_count_ = 0;
  std::vector<PendingFragment> active_;
  std::unordered_set<std::string> previous_ids_;
  std::unordered_map<std::string, ActiveRecord> active_index_;
};

struct Builder {
  struct Frame {
    ElementIdentity identity;
    std::string path;
    Range open_range;
    bool self_closing = false;
    std::size_t element_index = 0;
    std::size_t point_index = std::numeric_limits<std::size_t>::max();
    std::size_t edge_index = std::numeric_limits<std::size_t>::max();
  };

  DocumentRecord document;
  std::vector<ElementRecord> elements;
  std::vector<PointRecord> points;
  std::vector<EdgeRecord> edges;
  std::vector<Frame> stack;
  std::unordered_map<std::string, std::uint64_t> child_counts;
  std::vector<NamespaceDecl> pending_namespace_declarations;
  std::uint64_t ordinal = 0;
  bool root_seen = false;
  bool root_closed = false;
};

struct Impl {
  explicit Impl(ParserOptions initial_options)
      : options(std::move(initial_options)) {}

  ~Impl() {
    if (parser != nullptr) {
      XML_ParserFree(parser);
      parser = nullptr;
    }
  }

  ParserOptions options;
  StreamIngestor::OutcomeSink outcome_sink;
  StreamIngestor::PendingSink pending_sink;
  IngestSummary* summary = nullptr;
  PendingSummary* pending_summary = nullptr;
  PendingTracker* tracker = nullptr;

  std::string buffer;
  std::uint64_t buffer_absolute = 0;
  std::uint64_t total_input = 0;
  bool active = false;
  std::size_t fed = 0;
  std::size_t scan_from = 1;
  bool failed = false;
  XML_Error error_code = XML_ERROR_NONE;
  std::uint64_t error_absolute = 0;
  int error_count = 0;
  XML_Parser parser = nullptr;
  Builder builder;
  std::string_view source_view;
  std::chrono::steady_clock::time_point document_started;
  std::uint64_t document_index = 0;
  std::size_t pending_trace_emitted = 0;

  static Impl* from(void* user_data) {
    return static_cast<Impl*>(user_data);
  }

  static void XMLCALL start_namespace(void* user_data, const XML_Char* prefix,
                                      const XML_Char* uri) {
    Impl* self = from(user_data);
    NamespaceDecl decl;
    decl.prefix = prefix == nullptr ? "" : prefix;
    decl.uri = uri == nullptr ? "" : uri;
    self->builder.pending_namespace_declarations.push_back(std::move(decl));
  }

  static void XMLCALL start_element(void* user_data, const XML_Char* name,
                                    const XML_Char** atts) {
    Impl* self = from(user_data);
    Builder& b = self->builder;
    const long index = XML_GetCurrentByteIndex(self->parser);
    const int count = XML_GetCurrentByteCount(self->parser);
    const Range open_relative = event_range(self->source_view, index, count);
    const Range open = {
        b.document.range.begin + open_relative.begin,
        b.document.range.begin + open_relative.end,
    };

    ElementRecord element;
    element.ordinal = ++b.ordinal;
    element.depth = b.stack.size() + 1;
    element.identity = identity_from_expat(name);
    element.open_range = open;
    element.whole_range = open;
    element.self_closing =
        open_relative.end >= open_relative.begin + 2 &&
        self->source_view[open_relative.end - 2] == '/' &&
        self->source_view[open_relative.end - 1] == '>';

    const std::string parent_path =
        b.stack.empty() ? std::string() : b.stack.back().path;
    const std::string occurrence_key =
        parent_path + '\x1e' + element.identity.canonical_name;
    const std::uint64_t occurrence = ++b.child_counts[occurrence_key];
    element.path = format_open_path(parent_path,
                                    element.identity.canonical_name, occurrence);
    if (b.document.first_element_path.empty()) {
      b.document.first_element_path = element.path;
    }

    element.namespace_declarations =
        std::move(b.pending_namespace_declarations);
    b.pending_namespace_declarations.clear();

    std::size_t attr_cursor = open_relative.begin + 1;
    for (std::size_t i = 0; atts != nullptr && atts[i] != nullptr; i += 2) {
      Attribute attr;
      ElementIdentity identity = identity_from_expat(atts[i]);
      attr.qname = std::move(identity.qname);
      attr.prefix = std::move(identity.prefix);
      attr.local_name = std::move(identity.local_name);
      attr.namespace_uri = std::move(identity.namespace_uri);
      attr.canonical_name = std::move(identity.canonical_name);
      attr.value = atts[i + 1] == nullptr ? "" : atts[i + 1];

      const std::string needle = attr.qname;
      std::size_t found = self->source_view.find(needle, attr_cursor);
      if (found != std::string_view::npos && found < open_relative.end) {
        std::size_t p = found + needle.size();
        while (p < open_relative.end && is_ascii_space(
                                   static_cast<unsigned char>(
                                       self->source_view[p]))) {
          ++p;
        }
        if (p < open_relative.end && self->source_view[p] == '=') {
          ++p;
          while (p < open_relative.end && is_ascii_space(
                                     static_cast<unsigned char>(
                                         self->source_view[p]))) {
            ++p;
          }
          if (p < open_relative.end &&
              (self->source_view[p] == '"' || self->source_view[p] == '\'')) {
            const char quote = self->source_view[p];
            std::size_t q = p + 1;
            while (q < open_relative.end && self->source_view[q] != quote) ++q;
            if (q < open_relative.end) {
              attr.raw_range = {b.document.range.begin + p,
                                b.document.range.begin + q + 1};
              attr_cursor = q + 1;
            }
          }
        }
      }
      if (attr.raw_range.end == 0) attr.raw_range = open;
      element.attributes.push_back(std::move(attr));
    }

    const std::size_t element_index = b.elements.size();
    Builder::Frame frame;
    frame.identity = element.identity;
    frame.path = element.path;
    frame.open_range = element.open_range;
    frame.self_closing = element.self_closing;
    frame.element_index = element_index;

    if (is_control_namespace(element.identity.namespace_uri)) {
      if (is_point_name(element.identity.local_name)) {
        PointRecord point;
        point.code = attribute_value(
            element, {"code", "pointCode", "id", "点号", "编号"});
        if (!point.code.empty()) {
          point.canonical_name = element.identity.canonical_name;
          point.path = element.path;
          point.range = element.open_range;
          point.element_ordinal = element.ordinal;
          point.source_document = b.document.document;
          frame.point_index = b.points.size();
          b.points.push_back(std::move(point));
        }
      } else if (is_edge_name(element.identity.local_name)) {
        EdgeRecord edge;
        edge.from = attribute_value(
            element, {"from", "start", "source", "起点", "始点"});
        edge.to = attribute_value(
            element, {"to", "end", "target", "终点", "止点"});
        edge.observation = attribute_value(
            element, {"observation", "value", "观测值", "观测"});
        edge.weight =
            attribute_value(element, {"weight", "权", "权重"});
        edge.canonical_name = element.identity.canonical_name;
        edge.path = element.path;
        edge.range = element.open_range;
        edge.element_ordinal = element.ordinal;
        edge.source_document = b.document.document;
        frame.edge_index = b.edges.size();
        b.edges.push_back(std::move(edge));
      }
    }

    b.elements.push_back(std::move(element));
    if (!b.root_seen) b.root_seen = true;
    b.stack.push_back(std::move(frame));
  }

  static void XMLCALL end_element(void* user_data, const XML_Char*) {
    Impl* self = from(user_data);
    Builder& b = self->builder;
    if (b.stack.empty()) return;
    Builder::Frame frame = std::move(b.stack.back());
    b.stack.pop_back();

    const long index = XML_GetCurrentByteIndex(self->parser);
    const int count = XML_GetCurrentByteCount(self->parser);
    Range close;
    if (!frame.self_closing) {
      const Range relative = event_range(self->source_view, index, count);
      close = {b.document.range.begin + relative.begin,
               b.document.range.begin + relative.end};
    }

    ElementRecord& element = b.elements[frame.element_index];
    element.close_range = close;
    if (frame.self_closing) {
      element.whole_range = element.open_range;
    } else {
      element.whole_range = {element.open_range.begin, close.end};
    }
    if (frame.point_index != std::numeric_limits<std::size_t>::max()) {
      b.points[frame.point_index].range = element.whole_range;
    }
    if (frame.edge_index != std::numeric_limits<std::size_t>::max()) {
      b.edges[frame.edge_index].range = element.whole_range;
    }
    if (b.stack.empty()) b.root_closed = true;
  }

  void note_parse_error() {
    if (failed) return;
    failed = true;
    error_code = XML_GetErrorCode(parser);
    const long idx = XML_GetCurrentByteIndex(parser);
    const int count = XML_GetCurrentByteCount(parser);
    error_count = count;
    if (idx >= 0) {
      error_absolute = builder.document.range.begin +
                       static_cast<std::uint64_t>(idx);
    } else {
      error_absolute = builder.document.range.begin + fed;
    }
  }

  void feed_to(std::size_t limit) {
    if (failed || limit <= fed) return;
    source_view = std::string_view(buffer.data(), limit);
    const int rc = XML_Parse(parser, buffer.data() + fed, limit - fed, 0);
    fed = limit;
    if (rc == XML_STATUS_ERROR) note_parse_error();
  }

  void activate() {
    active = true;
    fed = 0;
    scan_from = 1;
    failed = false;
    error_code = XML_ERROR_NONE;
    error_absolute = 0;
    error_count = 0;
    ++document_index;
    builder = Builder{};
    builder.document.document = document_index;
    builder.document.range.begin = buffer_absolute;
    document_started = std::chrono::steady_clock::now();

    if (parser == nullptr) {
      parser = XML_ParserCreateNS(nullptr, kNamespaceSeparator);
    } else {
      XML_ParserReset(parser, nullptr);
    }
    XML_SetReturnNSTriplet(parser, 1);
    XML_SetUserData(parser, this);
    XML_SetStartNamespaceDeclHandler(parser, start_namespace);
    XML_SetStartElementHandler(parser, start_element);
    XML_SetEndElementHandler(parser, end_element);
    XML_SetParamEntityParsing(parser, XML_PARAM_ENTITY_PARSING_NEVER);
    XML_SetExternalEntityRefHandler(
        parser, [](XML_Parser, const XML_Char*, const XML_Char*,
                   const XML_Char*,
                   const XML_Char*) -> int { return XML_STATUS_ERROR; });
  }

  void finalize_document(std::size_t content_end, bool final_eof) {
    if (!active) return;
    content_end = trim_right(buffer, content_end);
    feed_to(content_end);
    if (!failed) {
      source_view = std::string_view(buffer.data(), content_end);
      const int rc = XML_Parse(parser, "", 0, 1);
      if (rc == XML_STATUS_ERROR) note_parse_error();
    }

    DocumentRecord& doc = builder.document;
    doc.range.end = buffer_absolute + content_end;
    if (error_absolute > doc.range.end) {
      error_absolute = doc.range.end;
    }
    doc.element_count = builder.elements.size();
    doc.point_count = builder.points.size();
    doc.edge_count = builder.edges.size();

    std::unordered_set<std::string> identities;
    identities.reserve(builder.elements.size() * 2 + 1);
    for (const auto& element : builder.elements) {
      identities.insert(element.identity.canonical_name);
    }
    doc.identity_count = identities.size();

    if (!failed && builder.root_closed) {
      doc.status = DocumentStatus::Accepted;
      doc.rejection_reason.clear();
      for (auto& point : builder.points) point.accepted = true;
      for (auto& edge : builder.edges) edge.accepted = true;
    } else {
      doc.status = DocumentStatus::Rejected;
      if (!failed) {
        failed = true;
        error_code = XML_ERROR_NO_ELEMENTS;
        error_absolute = doc.range.end;
      }
      doc.rejection_reason = rejection_reason(error_code);
      const char* message = XML_ErrorString(error_code);
      doc.error_detail = message == nullptr ? "" : message;
      doc.error_byte = error_absolute;
      doc.error_range.begin = error_absolute;
      const std::size_t error_len =
          error_count > 0 ? static_cast<std::size_t>(error_count) : 1;
      doc.error_range.end =
          std::min<std::uint64_t>(doc.range.end,
                                  error_absolute + error_len);
      doc.missing_range.begin = error_absolute;
      doc.missing_range.end = doc.range.end;
      for (const auto& frame : builder.stack) {
        OpenFragment fragment;
        fragment.kind = "unclosed_element";
        fragment.canonical_name = frame.identity.canonical_name;
        fragment.open_range = frame.open_range;
        fragment.expected = "</" + frame.identity.canonical_name + ">";
        doc.open_fragments.push_back(std::move(fragment));
      }
      for (auto& point : builder.points) {
        point.accepted = false;
        point.rejection_reason = doc.rejection_reason;
      }
      for (auto& edge : builder.edges) edge.accepted = false;
      if (options.keep_partial_elements) {
        doc.partial_elements = builder.elements;
        doc.partial_points = builder.points;
        doc.partial_edges = builder.edges;
      }
    }

    const auto now = std::chrono::steady_clock::now();
    const double elapsed_ms =
        std::chrono::duration<double, std::milli>(now - document_started)
            .count();
    summary->document_ms.push_back(elapsed_ms);
    ++summary->documents;
    summary->elements += doc.element_count;
    summary->points += doc.point_count;
    summary->edges += doc.edge_count;
    if (doc.status == DocumentStatus::Accepted) {
      ++summary->accepted_documents;
      if (doc.point_count == 0) ++summary->zero_point_documents;
      if (doc.element_count == 1) ++summary->single_marker_documents;
      bool leaf_only = doc.element_count > 1;
      std::size_t index = 0;
      for (const auto& element : builder.elements) {
        if (index != 0 && !element.self_closing) {
          leaf_only = false;
          break;
        }
        ++index;
      }
      if (leaf_only) ++summary->leaf_only_documents;
    } else {
      ++summary->rejected_documents;
    }

    DocumentOutcome outcome;
    outcome.document = std::move(doc);
    outcome.elements = std::move(builder.elements);
    outcome.points = std::move(builder.points);
    outcome.edges = std::move(builder.edges);
    if (outcome_sink) outcome_sink(std::move(outcome));

    builder = Builder{};
    source_view = {};
    active = false;
    (void)final_eof;
  }

  void reset_after(std::size_t consumed) {
    buffer.erase(0, consumed);
    buffer_absolute += consumed;
    active = false;
    fed = 0;
    scan_from = 1;
    failed = false;
  }

  void process(bool final_input) {
    while (true) {
      if (!active) {
        std::size_t cursor = 0;
        while (cursor < buffer.size() &&
               is_ascii_space(
                   static_cast<unsigned char>(buffer[cursor]))) {
          ++cursor;
        }
        if (cursor == buffer.size()) {
          if (final_input) {
            buffer.clear();
          }
          return;
        }
        if (buffer[cursor] != '<') {
          const std::size_t next = buffer.find('<', cursor + 1);
          if (next == std::string::npos) {
            const std::size_t dropped = buffer.size();
            buffer.clear();
            buffer_absolute += dropped;
            return;
          }
          cursor = next;
        }
        if (cursor != 0) {
          buffer.erase(0, cursor);
          buffer_absolute += cursor;
        }
        activate();
      }

      const std::size_t marker =
          find_next_declaration(buffer, scan_from);
      if (marker != std::string::npos) {
        finalize_document(marker, false);
        reset_after(marker);
        continue;
      }

      const std::size_t holdback = final_input ? 0 : kDeclarationHoldback;
      const std::size_t safe_end =
          buffer.size() > holdback ? buffer.size() - holdback : 0;
      if (safe_end > fed) feed_to(safe_end);
      if (buffer.size() > 5) {
        scan_from = std::max<std::size_t>(1, buffer.size() - 5);
      }

      if (final_input) {
        const std::size_t end = trim_right(buffer, buffer.size());
        finalize_document(end, true);
        buffer.clear();
      }
      return;
    }
  }
};

}  // namespace

ArrivalMode parse_arrival_mode(std::string_view name) {
  if (name == "whole" || name == "all") return ArrivalMode::Whole;
  if (name == "byte" || name == "bytes") return ArrivalMode::Byte;
  if (name == "name" || name == "tag-mid" || name == "utf8-name") {
    return ArrivalMode::Name;
  }
  if (name == "utf8" || name == "multibyte") return ArrivalMode::Utf8;
  if (name == "attr" || name == "attr-mid" || name == "attribute") {
    return ArrivalMode::Attribute;
  }
  if (name == "entity" || name == "entity-mid") {
    return ArrivalMode::Entity;
  }
  if (name == "burst" || name == "chunks") return ArrivalMode::Burst;
  if (name == "fixed") return ArrivalMode::Fixed;
  return ArrivalMode::Burst;
}

const char* arrival_mode_name(ArrivalMode mode) {
  switch (mode) {
    case ArrivalMode::Whole:
      return "whole";
    case ArrivalMode::Byte:
      return "byte";
    case ArrivalMode::Name:
      return "name";
    case ArrivalMode::Utf8:
      return "utf8";
    case ArrivalMode::Attribute:
      return "attribute";
    case ArrivalMode::Entity:
      return "entity";
    case ArrivalMode::Burst:
      return "burst";
    case ArrivalMode::Fixed:
      return "fixed";
  }
  return "burst";
}

std::uint64_t process_peak_rss_kib() { return current_rss_from_status(); }

struct StreamIngestor::Impl {
  explicit Impl(ParserOptions initial_options)
      : options(std::move(initial_options)),
        tracker(pending, std::min<std::size_t>(options.pending_trace_limit,
                                               200000)) {}

  ParserOptions options;
  PendingSummary pending;
  PendingTracker tracker;
  ::cnnet::Impl engine{options};
  OutcomeSink outcome_sink;
  PendingSink pending_sink;
  std::uint64_t offset = 0;
  bool finished = false;
};

StreamIngestor::StreamIngestor(ParserOptions options)
    : impl_(new Impl(std::move(options))) {
  impl_->engine.summary = &summary_;
  impl_->engine.pending_summary = &pending_;
  impl_->engine.tracker = &impl_->tracker;
  impl_->engine.outcome_sink = [this](DocumentOutcome&& outcome) {
    if (impl_->outcome_sink) impl_->outcome_sink(std::move(outcome));
  };
}

StreamIngestor::~StreamIngestor() = default;

void StreamIngestor::set_outcome_sink(OutcomeSink sink) {
  impl_->outcome_sink = std::move(sink);
}

void StreamIngestor::set_pending_sink(PendingSink sink) {
  impl_->pending_sink = std::move(sink);
}

void StreamIngestor::feed(const char* data, std::size_t length) {
  if (impl_->finished) return;
  if (data == nullptr || length == 0) return;
  summary_.input_bytes += length;
  impl_->offset += length;
  impl_->engine.total_input += length;
  impl_->engine.buffer.append(data, length);
  impl_->engine.process(false);

  if (impl_->options.track_pending) {
    impl_->tracker.scan(std::string_view(data, length),
                        impl_->offset - length);
    impl_->tracker.boundary(impl_->offset);
    if (impl_->pending_sink && impl_->options.emit_pending_trace &&
        impl_->engine.pending_trace_emitted <
            impl_->options.pending_trace_limit) {
      PendingSnapshot snapshot;
      snapshot.boundary_offset = impl_->offset;
      snapshot.active = impl_->tracker.active();
      ++impl_->engine.pending_trace_emitted;
      impl_->pending_sink(snapshot);
    }
  }
}

void StreamIngestor::finish() {
  if (impl_->finished) return;
  impl_->finished = true;
  impl_->engine.process(true);
  if (impl_->options.track_pending) {
    impl_->tracker.finish(impl_->offset);
  }
  pending_ = impl_->pending;
  summary_.peak_rss_kib = process_peak_rss_kib();
}

namespace {

class ArrivalChopper {
 public:
  explicit ArrivalChopper(ArrivalMode mode, std::size_t fixed_size)
      : mode_(mode), fixed_size_(fixed_size) {}

  void push(const char* data, std::size_t length,
            const std::function<void(const char*, std::size_t)>& emit) {
    if (mode_ == ArrivalMode::Whole) {
      if (length != 0) emit(data, length);
      return;
    }
    if (mode_ == ArrivalMode::Byte) {
      for (std::size_t i = 0; i < length; ++i) emit(data + i, 1);
      return;
    }
    if (mode_ == ArrivalMode::Burst) {
      static constexpr std::array<std::size_t, 16> kBurstSizes = {
          1,    3,     7,     15,    31,    63,     127,    255,
          511,  1023,  2047,  4095,  8191,  16383,  32767,  65536};
      std::size_t pos = 0;
      while (pos < length) {
        const std::size_t want =
            std::min(kBurstSizes[burst_index_ % kBurstSizes.size()],
                     length - pos);
        emit(data + pos, want);
        pos += want;
        ++burst_index_;
      }
      return;
    }
    if (mode_ == ArrivalMode::Fixed) {
      std::size_t pos = 0;
      while (pos < length) {
        const std::size_t want = std::min(fixed_size_, length - pos);
        emit(data + pos, want);
        pos += want;
      }
      return;
    }

    // Name/utf8/attribute/entity modes share a small lexical tracker and cut
    // only after a byte that leaves the requested token incomplete.
    std::size_t chunk_start = 0;
    for (std::size_t i = 0; i < length; ++i) {
      const unsigned char ch = static_cast<unsigned char>(data[i]);
      const bool want = should_cut(ch, i + 1 < length
                                          ? static_cast<unsigned char>(data[i + 1])
                                          : 0U);
      if (want) {
        emit(data + chunk_start, i + 1 - chunk_start);
        chunk_start = i + 1;
      }
      consume(ch);
    }
    if (chunk_start < length) emit(data + chunk_start, length - chunk_start);
  }

 private:
  enum class State {
    Text,
    AfterLt,
    Name,
    InTag,
    AttrName,
    BeforeValue,
    ValueDouble,
    ValueSingle,
    EndName,
    Entity
  };

  bool should_cut(unsigned char ch, unsigned char next) const {
    const bool lead = (ch & 0xC0U) == 0xC0U;
    switch (mode_) {
      case ArrivalMode::Name:
        if (state_ == State::Name && lead) return true;
        if (state_ == State::EndName && lead) return true;
        return false;
      case ArrivalMode::Utf8:
        return lead;
      case ArrivalMode::Attribute:
        return (state_ == State::ValueDouble || state_ == State::ValueSingle) &&
               lead;
      case ArrivalMode::Entity:
        if (state_ == State::Entity) {
          return ch != ';' && next != ';' && ch != '<' && ch != '>';
        }
        return false;
      default:
        return false;
    }
  }

  void consume(unsigned char ch) {
    if (state_ == State::Entity) {
      if (ch == ';' || ch == '<' || is_ascii_space(ch)) state_ = State::Text;
      return;
    }
    switch (state_) {
      case State::Text:
        if (ch == '<') state_ = State::AfterLt;
        else if (ch == '&') state_ = State::Entity;
        break;
      case State::AfterLt:
        if (ch == '/') state_ = State::EndName;
        else if (ch == '?' || ch == '!') state_ = State::InTag;
        else if (is_name_byte(ch)) state_ = State::Name;
        else state_ = State::Text;
        break;
      case State::Name:
        if (ch == '>' || ch == '/') state_ = State::Text;
        else if (is_ascii_space(ch)) state_ = State::InTag;
        break;
      case State::EndName:
        if (ch == '>') state_ = State::Text;
        else if (is_ascii_space(ch)) state_ = State::InTag;
        break;
      case State::InTag:
        if (ch == '>') state_ = State::Text;
        else if (ch == '"') state_ = State::ValueDouble;
        else if (ch == '\'') state_ = State::ValueSingle;
        else if (ch == '=') state_ = State::BeforeValue;
        break;
      case State::AttrName:
        if (ch == '=') state_ = State::BeforeValue;
        else if (ch == '>') state_ = State::Text;
        break;
      case State::BeforeValue:
        if (ch == '"') state_ = State::ValueDouble;
        else if (ch == '\'') state_ = State::ValueSingle;
        else if (ch == '>') state_ = State::Text;
        break;
      case State::ValueDouble:
        if (ch == '&') state_ = State::Entity;
        else if (ch == '"') state_ = State::InTag;
        break;
      case State::ValueSingle:
        if (ch == '&') state_ = State::Entity;
        else if (ch == '\'') state_ = State::InTag;
        break;
      case State::Entity:
        break;
    }
  }

  ArrivalMode mode_;
  std::size_t fixed_size_;
  std::size_t burst_index_ = 0;
  State state_ = State::Text;
};

}  // namespace

FileRunResult run_file(const std::string& path, ArrivalMode mode,
                       ParserOptions options,
                       StreamIngestor::OutcomeSink outcome_sink,
                       StreamIngestor::PendingSink pending_sink) {
  std::ifstream input(path, std::ios::binary);
  if (!input) {
    throw std::runtime_error("cannot open input: " + path);
  }

  StreamIngestor ingestor(options);
  ingestor.set_outcome_sink(std::move(outcome_sink));
  ingestor.set_pending_sink(std::move(pending_sink));
  ArrivalChopper chopper(mode, options.fixed_chunk_size);

  std::vector<char> block(1024U * 1024U);
  const auto started = std::chrono::steady_clock::now();
  while (input) {
    input.read(block.data(), static_cast<std::streamsize>(block.size()));
    const std::streamsize got = input.gcount();
    if (got <= 0) break;
    chopper.push(block.data(), static_cast<std::size_t>(got),
                 [&](const char* data, std::size_t length) {
                   ingestor.feed(data, length);
                 });
  }
  ingestor.finish();
  const auto ended = std::chrono::steady_clock::now();

  FileRunResult result;
  result.summary = ingestor.summary();
  result.pending = ingestor.pending_summary();
  result.summary.elapsed_ms =
      std::chrono::duration<double, std::milli>(ended - started).count();
  if (result.summary.elapsed_ms > 0.0) {
    result.summary.throughput_mib_s =
        (static_cast<double>(result.summary.input_bytes) /
         (1024.0 * 1024.0)) /
        (result.summary.elapsed_ms / 1000.0);
  }
  return result;
}

}  // namespace cnnet
