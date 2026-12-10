#include "birdstream/sinks.hpp"

#include <sstream>
#include <stdexcept>

#include "birdstream/protocol.hpp"

namespace birdstream {

JsonlAuditSink::JsonlAuditSink(const std::string& path) : out_(path) {
  if (!out_) throw std::runtime_error("cannot open audit sink: " + path);
}

std::string renderAuditJson(const CallRecord& record) {
  std::ostringstream out;
  out << "{";
  out << "\"call_id\":\"" << jsonEscape(record.callId) << "\",";
  out << "\"seq\":" << record.seq << ",";
  out << "\"state\":\"" << toString(record.state) << "\",";
  out << "\"verdict\":\"" << toString(record.verdict) << "\",";
  out << "\"reason\":\"" << toString(record.reason) << "\",";
  out << "\"begin_offset\":" << record.beginOffset << ",";
  out << "\"end_offset\":" << record.endOffset << ",";
  out << "\"terminal_offset\":" << record.terminalOffset << ",";
  out << "\"fragment_count\":" << record.fragmentCount << ",";
  out << "\"malformed_count\":" << record.malformedCount << ",";
  out << "\"params\":{";
  bool first = true;
  for (const auto& item : record.params) {
    if (!first) out << ",";
    first = false;
    out << "\"" << jsonEscape(item.first) << "\":\""
        << jsonEscape(item.second) << "\"";
  }
  out << "},\"missing\":[";
  first = true;
  for (const auto& item : record.missingParams) {
    if (!first) out << ",";
    first = false;
    out << "\"" << jsonEscape(item) << "\"";
  }
  out << "],\"fragments\":[";
  for (std::size_t i = 0; i < record.fragments.size(); ++i) {
    const FragmentRecord& fragment = record.fragments[i];
    if (i) out << ",";
    out << "{";
    out << "\"param\":\"" << jsonEscape(fragment.paramName) << "\",";
    out << "\"text\":\"" << jsonEscape(fragment.assembled) << "\",";
    out << "\"malformed\":" << (fragment.malformed ? "true" : "false") << ",";
    out << "\"crc_expected\":" << fragment.crcExpected << ",";
    out << "\"crc_actual\":" << fragment.crcActual << ",";
    out << "\"byte_begin\":" << fragment.byteBegin << ",";
    out << "\"byte_end\":" << fragment.byteEnd;
    out << "}";
  }
  out << "]}";
  return out.str();
}

void JsonlAuditSink::operator()(const CallRecord& record) {
  out_ << renderAuditJson(record) << '\n';
  ++lines_;
}

ListSink::ListSink(const std::string& writablePath, const std::string& resendPath,
                   const std::string& cancelledPath)
    : writable_(writablePath), resend_(resendPath), cancelled_(cancelledPath) {
  if (!writable_ || !resend_ || !cancelled_) {
    throw std::runtime_error("cannot open list sinks");
  }
}

void ListSink::operator()(const CallRecord& record) {
  std::string line = renderAuditJson(record) + '\n';
  switch (record.verdict) {
    case Verdict::Writable:
      writable_ << line;
      ++writableCount;
      break;
    case Verdict::Resend:
      resend_ << line;
      ++resendCount;
      break;
    case Verdict::Cancelled:
    case Verdict::Dropped:
      cancelled_ << line;
      ++cancelledCount;
      break;
  }
}

std::string renderSummary(const ParserStats& stats) {
  std::ostringstream out;
  out << "total_bytes=" << stats.totalBytes << '\n';
  out << "physical_lines=" << stats.physicalLines << '\n';
  out << "total_calls=" << stats.totalCalls << '\n';
  out << "completed=" << stats.completedCalls << '\n';
  out << "cancelled=" << stats.cancelledCalls << '\n';
  out << "truncated=" << stats.truncatedCalls << '\n';
  out << "empty=" << stats.emptyCalls << '\n';
  out << "malformed_calls=" << stats.malformedCalls << '\n';
  out << "writable=" << stats.writableCalls << '\n';
  out << "resend=" << stats.resendCalls << '\n';
  out << "dropped=" << stats.droppedCalls << '\n';
  out << "missing_param_resends=" << stats.missingParamResends << '\n';
  out << "malformed_fragment_resends=" << stats.malformedFragmentResends
      << '\n';
  out << "truncated_resends=" << stats.truncatedResends << '\n';
  out << "empty_resends=" << stats.emptyResends << '\n';
  out << "total_fragments=" << stats.totalFragments << '\n';
  out << "malformed_fragments=" << stats.malformedFragments << '\n';
  out << "duplicate_begin=" << stats.duplicateBegin << '\n';
  out << "orphan_fragments=" << stats.orphanFragments << '\n';
  out << "malformed_control=" << stats.malformedControl << '\n';
  out << "open_slots_at_eof=" << stats.openSlotsAtEof << '\n';
  return out.str();
}

}  // namespace birdstream
