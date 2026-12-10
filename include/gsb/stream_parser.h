#pragma once

#include <cstddef>
#include <cstdint>
#include <functional>
#include <memory>
#include <optional>
#include <string>
#include <string_view>
#include <vector>

namespace gsb {

struct ByteRange {
  std::uint64_t begin = 0;
  std::uint64_t end = 0;

  bool empty() const noexcept { return begin == end; }
  std::uint64_t size() const noexcept { return end - begin; }
};

enum class TextCategory {
  element_text,
  tail_text,
  cdata,
  comment,
};

const char* to_string(TextCategory category) noexcept;

struct Attribute {
  std::string name;
  std::string value;
  ByteRange name_range;
  ByteRange value_range;
  ByteRange range;
};

struct TextSegment {
  TextCategory category = TextCategory::element_text;
  std::string content;
  ByteRange range;
  bool cdata = false;
};

struct Element {
  std::uint64_t doc_index = 0;
  std::uint64_t ordinal = 0;
  std::string path;
  std::string parent_path;
  std::string name;
  std::string id;
  bool has_id = false;
  bool duplicate_id = false;
  std::uint32_t id_occurrence = 0;
  bool empty = false;
  bool self_closing = false;
  ByteRange range;
  ByteRange start_tag_range;
  ByteRange end_tag_range;
  ByteRange text_range;
  ByteRange tail_range;
  std::string text;
  std::string tail;
  std::vector<Attribute> attributes;
  std::vector<TextSegment> text_segments;
  std::vector<TextSegment> tail_segments;
};

enum class RejectReason {
  attribute_quote_unclosed,
  illegal_element_name,
  illegal_text_character,
  element_unclosed,
};

const char* to_string(RejectReason reason) noexcept;

struct Reject {
  std::uint64_t doc_index = 0;
  std::uint64_t ordinal = 0;
  std::string path;
  RejectReason reason = RejectReason::element_unclosed;
  ByteRange stopped;
  std::string detail;
};

enum class DocumentStatus {
  complete,
  partial,
  rejected,
};

const char* to_string(DocumentStatus status) noexcept;

struct DocumentAudit {
  std::uint64_t doc_index = 0;
  ByteRange range;
  DocumentStatus status = DocumentStatus::complete;
  bool root_only = false;
  std::uint64_t element_count = 0;
  std::uint64_t rejected_element_count = 0;
  std::uint64_t reject_count = 0;
  std::uint64_t resume_doc_index = 0;
  std::string resume_path;
  std::vector<RejectReason> reasons;
};

struct Pending {
  std::uint64_t doc_index = 0;
  std::string path;
  std::string phase;
  ByteRange range;
  RejectReason reason_if_stream_ends = RejectReason::element_unclosed;
};

struct ParseOptions {
  std::string id_attribute = "id";
  bool track_comments = true;
  bool reject_duplicate_ids = false;
};

struct ParseResult {
  std::vector<Element> elements;
  std::vector<Reject> rejects;
  std::vector<DocumentAudit> documents;
  std::vector<Pending> final_pending;
  std::uint64_t bytes_fed = 0;
};

class StreamParser {
 public:
  struct Callbacks {
    std::function<void(const Element&)> on_element;
    std::function<void(const Reject&)> on_reject;
    std::function<void(const DocumentAudit&)> on_document;
  };

  explicit StreamParser(Callbacks callbacks = {}, ParseOptions options = {});
  ~StreamParser();

  StreamParser(const StreamParser&) = delete;
  StreamParser& operator=(const StreamParser&) = delete;
  StreamParser(StreamParser&&) noexcept;
  StreamParser& operator=(StreamParser&&) noexcept;

  void feed(std::string_view chunk);
  void finish();

  std::uint64_t bytes_fed() const noexcept;
  bool finished() const noexcept;

  // A snapshot of the unresolved lexical items at the current arrival boundary.
  std::vector<Pending> pending() const;

  // Completed audits are available after finish().  The resume fields are
  // resolved across documents at that point.
  const std::vector<DocumentAudit>& documents() const;
  const std::vector<Reject>& rejects() const;

 private:
  struct Impl;
  std::unique_ptr<Impl> impl_;
};

ParseResult parse_stream(std::string_view bytes,
                         std::size_t chunk_size = 64 * 1024,
                         ParseOptions options = {});

}  // namespace gsb
