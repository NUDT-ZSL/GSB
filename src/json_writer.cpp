#include "cnnet/json_writer.hpp"

#include <cstdio>
#include <string>
#include <vector>

namespace cnnet {

namespace {

void append_hex_escape(std::string& out, unsigned char ch) {
  static constexpr char kHex[] = "0123456789abcdef";
  out += "\\u00";
  out.push_back(kHex[(ch >> 4U) & 0x0FU]);
  out.push_back(kHex[ch & 0x0FU]);
}

void append_range(std::string& out, const Range& range) {
  out += '[';
  out += std::to_string(range.begin);
  out += ',';
  out += std::to_string(range.end);
  out += ']';
}

}  // namespace

std::string json_quote(std::string_view value) {
  std::string out;
  out.reserve(value.size() + 2);
  out.push_back('"');
  for (unsigned char ch : value) {
    switch (ch) {
      case '"':
        out += "\\\"";
        break;
      case '\\':
        out += "\\\\";
        break;
      case '\b':
        out += "\\b";
        break;
      case '\f':
        out += "\\f";
        break;
      case '\n':
        out += "\\n";
        break;
      case '\r':
        out += "\\r";
        break;
      case '\t':
        out += "\\t";
        break;
      default:
        if (ch < 0x20U) {
          append_hex_escape(out, ch);
        } else {
          out.push_back(static_cast<char>(ch));
        }
        break;
    }
  }
  out.push_back('"');
  return out;
}

std::string range_json(const Range& range) {
  std::string out;
  append_range(out, range);
  return out;
}

std::string element_json(const ElementRecord& element) {
  std::string out;
  out.reserve(320 + element.attributes.size() * 96);
  out += "{\"ordinal\":";
  out += std::to_string(element.ordinal);
  out += ",\"depth\":";
  out += std::to_string(element.depth);
  out += ",\"path\":";
  out += json_quote(element.path);
  out += ",\"qname\":";
  out += json_quote(element.identity.qname);
  out += ",\"prefix\":";
  out += json_quote(element.identity.prefix);
  out += ",\"local_name\":";
  out += json_quote(element.identity.local_name);
  out += ",\"namespace_uri\":";
  out += json_quote(element.identity.namespace_uri);
  out += ",\"canonical_name\":";
  out += json_quote(element.identity.canonical_name);
  out += ",\"open_range\":";
  append_range(out, element.open_range);
  out += ",\"close_range\":";
  if (element.close_range.end == 0 && !element.self_closing) {
    out += "null";
  } else if (element.self_closing) {
    out += "null";
  } else {
    append_range(out, element.close_range);
  }
  out += ",\"whole_range\":";
  append_range(out, element.whole_range);
  out += ",\"self_closing\":";
  out += element.self_closing ? "true" : "false";
  out += ",\"namespace_declarations\":[";
  for (std::size_t i = 0; i < element.namespace_declarations.size(); ++i) {
    if (i != 0) out += ',';
    const auto& decl = element.namespace_declarations[i];
    out += "{\"prefix\":";
    out += json_quote(decl.prefix);
    out += ",\"uri\":";
    out += json_quote(decl.uri);
    out += '}';
  }
  out += "],\"attributes\":[";
  for (std::size_t i = 0; i < element.attributes.size(); ++i) {
    if (i != 0) out += ',';
    const auto& attr = element.attributes[i];
    out += "{\"qname\":";
    out += json_quote(attr.qname);
    out += ",\"prefix\":";
    out += json_quote(attr.prefix);
    out += ",\"local_name\":";
    out += json_quote(attr.local_name);
    out += ",\"namespace_uri\":";
    out += json_quote(attr.namespace_uri);
    out += ",\"canonical_name\":";
    out += json_quote(attr.canonical_name);
    out += ",\"value\":";
    out += json_quote(attr.value);
    out += ",\"raw_range\":";
    append_range(out, attr.raw_range);
    out += '}';
  }
  out += "]}";
  return out;
}

std::string point_json(const PointRecord& point) {
  std::string out;
  out.reserve(256 + point.code.size());
  out += "{\"code\":";
  out += json_quote(point.code);
  out += ",\"canonical_name\":";
  out += json_quote(point.canonical_name);
  out += ",\"path\":";
  out += json_quote(point.path);
  out += ",\"range\":";
  append_range(out, point.range);
  out += ",\"element_ordinal\":";
  out += std::to_string(point.element_ordinal);
  out += ",\"source_document\":";
  out += std::to_string(point.source_document);
  out += ",\"accepted\":";
  out += point.accepted ? "true" : "false";
  out += ",\"rejection_reason\":";
  out += point.rejection_reason.empty() ? "null"
                                        : json_quote(point.rejection_reason);
  out += ",\"continued_by_document\":";
  if (point.continued_by_document == 0) {
    out += "null";
  } else {
    out += std::to_string(point.continued_by_document);
  }
  out += '}';
  return out;
}

std::string edge_json(const EdgeRecord& edge) {
  std::string out;
  out.reserve(320 + edge.from.size() + edge.to.size());
  out += "{\"from\":";
  out += json_quote(edge.from);
  out += ",\"to\":";
  out += json_quote(edge.to);
  out += ",\"observation\":";
  out += json_quote(edge.observation);
  out += ",\"weight\":";
  out += json_quote(edge.weight);
  out += ",\"canonical_name\":";
  out += json_quote(edge.canonical_name);
  out += ",\"path\":";
  out += json_quote(edge.path);
  out += ",\"range\":";
  append_range(out, edge.range);
  out += ",\"element_ordinal\":";
  out += std::to_string(edge.element_ordinal);
  out += ",\"source_document\":";
  out += std::to_string(edge.source_document);
  out += ",\"accepted\":";
  out += edge.accepted ? "true" : "false";
  out += '}';
  return out;
}

std::string document_json(const DocumentRecord& document,
                          const std::string& status_override) {
  const std::string status =
      status_override.empty()
          ? (document.status == DocumentStatus::Accepted ? "accepted"
                                                         : "rejected")
          : status_override;
  std::string out;
  out.reserve(512);
  out += "{\"document\":";
  out += std::to_string(document.document);
  out += ",\"range\":";
  append_range(out, document.range);
  out += ",\"status\":";
  out += json_quote(status);
  out += ",\"rejection_reason\":";
  out += document.rejection_reason.empty()
             ? "null"
             : json_quote(document.rejection_reason);
  out += ",\"error_detail\":";
  out += document.error_detail.empty() ? "null"
                                      : json_quote(document.error_detail);
  out += ",\"error_byte\":";
  out += std::to_string(document.error_byte);
  out += ",\"error_range\":";
  if (document.error_range.end == 0 && document.error_range.begin == 0) {
    out += "null";
  } else {
    append_range(out, document.error_range);
  }
  out += ",\"missing_range\":";
  if (document.missing_range.end == 0 && document.missing_range.begin == 0) {
    out += "null";
  } else {
    append_range(out, document.missing_range);
  }
  out += ",\"next_accepted_document\":";
  if (document.next_accepted_document == 0) {
    out += "null";
  } else {
    out += std::to_string(document.next_accepted_document);
  }
  out += ",\"element_count\":";
  out += std::to_string(document.element_count);
  out += ",\"point_count\":";
  out += std::to_string(document.point_count);
  out += ",\"edge_count\":";
  out += std::to_string(document.edge_count);
  out += ",\"identity_count\":";
  out += std::to_string(document.identity_count);
  out += ",\"first_element_path\":";
  out += document.first_element_path.empty()
             ? "null"
             : json_quote(document.first_element_path);
  out += ",\"open_fragments\":[";
  for (std::size_t i = 0; i < document.open_fragments.size(); ++i) {
    if (i != 0) out += ',';
    const auto& fragment = document.open_fragments[i];
    out += "{\"kind\":";
    out += json_quote(fragment.kind);
    out += ",\"canonical_name\":";
    out += json_quote(fragment.canonical_name);
    out += ",\"open_range\":";
    append_range(out, fragment.open_range);
    out += ",\"expected\":";
    out += json_quote(fragment.expected);
    out += '}';
  }
  out += "],\"partial_element_count\":";
  out += std::to_string(document.partial_elements.size());
  out += ",\"partial_point_count\":";
  out += std::to_string(document.partial_points.size());
  out += ",\"partial_edge_count\":";
  out += std::to_string(document.partial_edges.size());
  out += '}';
  return out;
}

std::string pending_pair_json(const PendingPair& pair) {
  std::string out;
  out += "{\"id\":";
  out += json_quote(pair.id);
  out += ",\"kind\":";
  out += json_quote(pair.kind);
  out += ",\"opened_range\":";
  append_range(out, pair.opened_range);
  out += ",\"closed_range\":";
  if (pair.resolved) {
    append_range(out, pair.closed_range);
  } else {
    out += "null";
  }
  out += ",\"expected\":";
  out += json_quote(pair.expected);
  out += ",\"resolved\":";
  out += pair.resolved ? "true" : "false";
  out += ",\"duplicate_finalization\":";
  out += pair.duplicate_finalization ? "true" : "false";
  out += '}';
  return out;
}

std::string pending_fragment_json(const PendingFragment& fragment) {
  std::string out;
  out += "{\"id\":";
  out += json_quote(fragment.id);
  out += ",\"kind\":";
  out += json_quote(fragment.kind);
  out += ",\"range\":";
  append_range(out, fragment.range);
  out += ",\"expected\":";
  out += json_quote(fragment.expected);
  out += '}';
  return out;
}

}  // namespace cnnet
