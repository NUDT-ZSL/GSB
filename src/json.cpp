#include "json.h"

#include <cmath>
#include <cstdio>
#include <iomanip>
#include <sstream>

namespace gsb::detail {
namespace {

void appendIndent(std::string& out, int depth, bool pretty) {
  if (!pretty) {
    return;
  }
  out.push_back('\n');
  out.append(static_cast<std::size_t>(depth) * 2, ' ');
}

void appendComma(std::string& out, bool pretty) {
  out.push_back(',');
  if (!pretty) {
    return;
  }
}

}  // namespace

void appendJsonString(std::string& out, std::string_view value) {
  out.push_back('"');
  static constexpr char kHex[] = "0123456789abcdef";
  for (unsigned char c : value) {
    switch (c) {
      case '"':
        out.append("\\\"");
        break;
      case '\\':
        out.append("\\\\");
        break;
      case '\b':
        out.append("\\b");
        break;
      case '\f':
        out.append("\\f");
        break;
      case '\n':
        out.append("\\n");
        break;
      case '\r':
        out.append("\\r");
        break;
      case '\t':
        out.append("\\t");
        break;
      default:
        if (c < 0x20) {
          out.append("\\u00");
          out.push_back(kHex[c >> 4]);
          out.push_back(kHex[c & 0x0F]);
        } else {
          out.push_back(static_cast<char>(c));
        }
    }
  }
  out.push_back('"');
}

std::string jsonString(std::string_view value) {
  std::string out;
  appendJsonString(out, value);
  return out;
}

std::string jsonNumber(double value) {
  if (!std::isfinite(value)) {
    return "0";
  }
  if (std::floor(value) == value &&
      std::fabs(value) < 9.0e15) {
    return std::to_string(static_cast<long long>(value));
  }
  std::ostringstream stream;
  stream << std::setprecision(17) << value;
  return stream.str();
}

std::string snapshotToJson(const Snapshot& snapshot, bool pretty) {
  std::string out;
  out.reserve(4096);
  out.push_back('{');
  appendIndent(out, 1, pretty);
  out.append("\"documents\":");
  out.append(std::to_string(snapshot.stats.documents));
  appendComma(out, pretty);
  appendIndent(out, 1, pretty);
  out.append("\"active_sections\":[");

  for (std::size_t i = 0; i < snapshot.active_sections.size(); ++i) {
    const auto& section = snapshot.active_sections[i];
    if (i != 0) {
      appendComma(out, pretty);
    }
    appendIndent(out, 2, pretty);
    out.push_back('{');
    appendIndent(out, 3, pretty);
    out.append("\"id\":");
    appendJsonString(out, section.id);
    out.push_back(',');
    appendIndent(out, 3, pretty);
    out.append("\"station\":");
    appendJsonString(out, section.station);
    out.push_back(',');
    appendIndent(out, 3, pretty);
    out.append("\"interval\":");
    appendJsonString(out, section.interval);
    out.push_back(',');
    appendIndent(out, 3, pretty);
    out.append("\"start\":");
    appendJsonString(out, section.start);
    out.push_back(',');
    appendIndent(out, 3, pretty);
    out.append("\"end\":");
    appendJsonString(out, section.end);
    out.push_back(',');
    appendIndent(out, 3, pretty);
    out.append("\"status\":");
    appendJsonString(out, section.status);
    out.push_back(',');
    appendIndent(out, 3, pretty);
    out.append("\"budget\":");
    out.append(jsonNumber(section.budget));
    out.push_back(',');
    appendIndent(out, 3, pretty);
    out.append("\"document\":");
    out.append(std::to_string(section.document));
    if (section.basis != nullptr) {
      out.push_back(',');
      appendIndent(out, 3, pretty);
      out.append("\"basis\":");
      appendJsonString(out, section.basis);
    }
    appendIndent(out, 2, pretty);
    out.push_back('}');
  }
  if (!snapshot.active_sections.empty()) {
    appendIndent(out, 1, pretty);
  }
  out.append("],");
  appendIndent(out, 1, pretty);
  out.append("\"interval_budgets\":[");

  for (std::size_t i = 0; i < snapshot.interval_budgets.size(); ++i) {
    const auto& interval = snapshot.interval_budgets[i];
    if (i != 0) {
      appendComma(out, pretty);
    }
    appendIndent(out, 2, pretty);
    out.push_back('{');
    appendIndent(out, 3, pretty);
    out.append("\"station\":");
    appendJsonString(out, interval.station);
    out.push_back(',');
    appendIndent(out, 3, pretty);
    out.append("\"interval\":");
    appendJsonString(out, interval.interval);
    out.push_back(',');
    appendIndent(out, 3, pretty);
    out.append("\"occupied\":");
    out.append(jsonNumber(interval.occupied));
    out.push_back(',');
    appendIndent(out, 3, pretty);
    out.append("\"sections\":");
    out.append(std::to_string(interval.sections));
    appendIndent(out, 2, pretty);
    out.push_back('}');
  }
  if (!snapshot.interval_budgets.empty()) {
    appendIndent(out, 1, pretty);
  }
  out.append("],");
  appendIndent(out, 1, pretty);
  out.append("\"rejects\":[");

  for (std::size_t i = 0; i < snapshot.rejects.size(); ++i) {
    const auto& reject = snapshot.rejects[i];
    if (i != 0) {
      appendComma(out, pretty);
    }
    appendIndent(out, 2, pretty);
    out.push_back('{');
    appendIndent(out, 3, pretty);
    out.append("\"category\":");
    appendJsonString(out, rejectCategoryToken(reject.category));
    out.push_back(',');
    appendIndent(out, 3, pretty);
    out.append("\"category_zh\":");
    appendJsonString(out, rejectCategoryText(reject.category));
    out.push_back(',');
    appendIndent(out, 3, pretty);
    out.append("\"document\":");
    out.append(std::to_string(reject.document));
    out.push_back(',');
    appendIndent(out, 3, pretty);
    out.append("\"document_id\":");
    appendJsonString(out, reject.document_id);
    out.push_back(',');
    appendIndent(out, 3, pretty);
    out.append("\"offset\":");
    out.append(std::to_string(reject.offset));
    out.push_back(',');
    appendIndent(out, 3, pretty);
    out.append("\"relative_offset\":");
    out.append(std::to_string(reject.offset));
    out.push_back(',');
    appendIndent(out, 3, pretty);
    out.append("\"fault_offset\":");
    out.append(std::to_string(reject.fault_offset));
    out.push_back(',');
    appendIndent(out, 3, pretty);
    out.append("\"tag\":");
    appendJsonString(out, reject.tag);
    out.push_back(',');
    appendIndent(out, 3, pretty);
    out.append("\"detail\":");
    appendJsonString(out, reject.detail);
    appendIndent(out, 2, pretty);
    out.push_back('}');
  }
  if (!snapshot.rejects.empty()) {
    appendIndent(out, 1, pretty);
  }
  out.append("],");
  appendIndent(out, 1, pretty);
  out.append("\"stats\":{");
  appendIndent(out, 2, pretty);
  out.append("\"input_bytes\":");
  out.append(std::to_string(snapshot.stats.input_bytes));
  out.push_back(',');
  appendIndent(out, 2, pretty);
  out.append("\"documents\":");
  out.append(std::to_string(snapshot.stats.documents));
  out.push_back(',');
  appendIndent(out, 2, pretty);
  out.append("\"events\":");
  out.append(std::to_string(snapshot.stats.events));
  out.push_back(',');
  appendIndent(out, 2, pretty);
  out.append("\"accepted_sections\":");
  out.append(std::to_string(snapshot.stats.accepted_sections));
  out.push_back(',');
  appendIndent(out, 2, pretty);
  out.append("\"corrected_sections\":");
  out.append(std::to_string(snapshot.stats.corrected_sections));
  out.push_back(',');
  appendIndent(out, 2, pretty);
  out.append("\"canceled_sections\":");
  out.append(std::to_string(snapshot.stats.canceled_sections));
  out.push_back(',');
  appendIndent(out, 2, pretty);
  out.append("\"rejected_fragments\":");
  out.append(std::to_string(snapshot.stats.rejected_fragments));
  out.push_back(',');
  appendIndent(out, 2, pretty);
  out.append("\"recovered_charset_values\":");
  out.append(std::to_string(snapshot.stats.recovered_charset_values));
  appendIndent(out, 1, pretty);
  out.push_back('}');
  appendIndent(out, 0, pretty);
  out.push_back('}');
  if (pretty) {
    out.push_back('\n');
  }
  return out;
}

}  // namespace gsb::detail
