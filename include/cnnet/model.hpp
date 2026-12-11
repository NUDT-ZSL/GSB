#pragma once

#include <cstdint>
#include <string>
#include <vector>

namespace cnnet {

struct Range {
  std::uint64_t begin = 0;
  std::uint64_t end = 0;

  bool valid() const { return end >= begin; }
  std::uint64_t length() const { return end - begin; }
};

struct Attribute {
  std::string qname;
  std::string prefix;
  std::string local_name;
  std::string namespace_uri;
  std::string canonical_name;
  std::string value;
  Range raw_range;
};

struct NamespaceDecl {
  std::string prefix;
  std::string uri;
};

struct ElementIdentity {
  std::string qname;
  std::string prefix;
  std::string local_name;
  std::string namespace_uri;
  std::string canonical_name;
};

struct ElementRecord {
  std::uint64_t ordinal = 0;
  std::uint64_t depth = 0;
  std::string path;
  ElementIdentity identity;
  Range open_range;
  Range close_range;
  Range whole_range;
  bool self_closing = false;
  std::vector<Attribute> attributes;
  std::vector<NamespaceDecl> namespace_declarations;
};

struct PointRecord {
  std::string code;
  std::string canonical_name;
  std::string path;
  Range range;
  std::uint64_t element_ordinal = 0;
  std::uint64_t source_document = 0;
  bool accepted = false;
  std::string rejection_reason;
  std::uint64_t continued_by_document = 0;
};

struct EdgeRecord {
  std::string from;
  std::string to;
  std::string observation;
  std::string weight;
  std::string canonical_name;
  std::string path;
  Range range;
  std::uint64_t element_ordinal = 0;
  std::uint64_t source_document = 0;
  bool accepted = false;
};

struct OpenFragment {
  std::string kind;
  std::string canonical_name;
  Range open_range;
  std::string expected;
};

enum class DocumentStatus {
  Accepted,
  Rejected
};

struct DocumentRecord {
  std::uint64_t document = 0;
  Range range;
  DocumentStatus status = DocumentStatus::Rejected;
  std::string rejection_reason;
  std::string error_detail;
  std::uint64_t error_byte = 0;
  Range error_range;
  Range missing_range;
  std::uint64_t next_accepted_document = 0;
  std::uint64_t element_count = 0;
  std::uint64_t point_count = 0;
  std::uint64_t edge_count = 0;
  std::uint64_t identity_count = 0;
  std::vector<OpenFragment> open_fragments;
  std::vector<ElementRecord> partial_elements;
  std::vector<PointRecord> partial_points;
  std::vector<EdgeRecord> partial_edges;
  std::string first_element_path;
};

struct DocumentOutcome {
  DocumentRecord document;
  std::vector<ElementRecord> elements;
  std::vector<PointRecord> points;
  std::vector<EdgeRecord> edges;
};

struct PendingFragment {
  std::string id;
  std::string kind;
  Range range;
  std::string expected;
};

struct PendingSnapshot {
  std::uint64_t boundary_offset = 0;
  std::vector<PendingFragment> active;
};

struct PendingPair {
  std::string id;
  std::string kind;
  Range opened_range;
  Range closed_range;
  std::string expected;
  bool resolved = false;
  bool duplicate_finalization = false;
};

struct PendingSummary {
  std::uint64_t boundaries = 0;
  std::uint64_t opened = 0;
  std::uint64_t resolved = 0;
  std::uint64_t unresolved = 0;
  std::uint64_t duplicate_finalizations = 0;
  std::uint64_t lost = 0;
  bool pairs_truncated = false;
  std::vector<PendingPair> pairs;
  std::vector<PendingFragment> unresolved_at_eof;
};

struct IngestSummary {
  std::uint64_t input_bytes = 0;
  std::uint64_t documents = 0;
  std::uint64_t accepted_documents = 0;
  std::uint64_t rejected_documents = 0;
  std::uint64_t elements = 0;
  std::uint64_t points = 0;
  std::uint64_t edges = 0;
  std::uint64_t zero_point_documents = 0;
  std::uint64_t single_marker_documents = 0;
  std::uint64_t leaf_only_documents = 0;
  std::uint64_t rejection_cascade_errors = 0;
  std::uint64_t peak_rss_kib = 0;
  double elapsed_ms = 0.0;
  double throughput_mib_s = 0.0;
  std::vector<double> document_ms;
};

}  // namespace cnnet
