#include "ldf/json_output.hpp"

#include <cstdio>
#include <iomanip>
#include <sstream>

namespace ldf {

std::string json_escape(std::string_view value) {
  std::string out;
  out.reserve(value.size() + 8);
  for (unsigned char c : value) {
    switch (c) {
      case '"': out += "\\\""; break;
      case '\\': out += "\\\\"; break;
      case '\b': out += "\\b"; break;
      case '\f': out += "\\f"; break;
      case '\n': out += "\\n"; break;
      case '\r': out += "\\r"; break;
      case '\t': out += "\\t"; break;
      default:
        if (c < 0x20) {
          char buffer[8];
          std::snprintf(buffer, sizeof(buffer), "\\u%04x", static_cast<unsigned>(c));
          out += buffer;
        } else {
          out.push_back(static_cast<char>(c));
        }
        break;
    }
  }
  return out;
}

namespace {

std::string q(std::string_view value) {
  return "\"" + json_escape(value) + "\"";
}

std::string chunk_json(const ChunkInfo& chunk) {
  std::ostringstream out;
  out << "{\"index\":" << chunk.index << ",\"start\":" << chunk.start
      << ",\"end\":" << chunk.end << '}';
  return out.str();
}

std::string range_json(const ByteRange& range) {
  std::ostringstream out;
  out << "{\"start\":" << range.start << ",\"end\":" << range.end << '}';
  return out.str();
}

std::string rejection_json(const Rejection& rejection) {
  std::ostringstream out;
  out << "{\"code\":" << q(rejection.code)
      << ",\"category\":" << q(rejection.category)
      << ",\"message\":" << q(rejection.message)
      << ",\"target_call_id\":" << q(rejection.target_call_id)
      << ",\"offset\":" << rejection.offset
      << ",\"end\":" << rejection.end << '}';
  return out.str();
}

std::string parameter_json(const Parameter& parameter) {
  std::ostringstream out;
  out << "{\"segment_id\":" << q(parameter.segment_id)
      << ",\"key\":" << q(parameter.key)
      << ",\"encoding\":" << q(parameter.encoding)
      << ",\"value\":" << q(parameter.value)
      << ",\"offset\":" << parameter.offset
      << ",\"end\":" << parameter.end << '}';
  return out.str();
}

std::string command_json(const Command& command) {
  std::ostringstream out;
  out << "{\"sequence\":" << command.sequence
      << ",\"command_id\":" << q(command.command_id)
      << ",\"type\":" << q(command.type)
      << ",\"target\":" << q(command.target)
      << ",\"payload\":" << q(command.payload)
      << ",\"offset\":" << command.offset
      << ",\"end\":" << command.end
      << ",\"dispatched\":" << (command.dispatched ? "true" : "false") << '}';
  return out.str();
}

}  // namespace

std::string render_ledger_line(const CallRecord& call) {
  std::ostringstream out;
  out << '{'
      << "\"call_id\":" << q(call.call_id)
      << ",\"recipe_id\":" << q(call.recipe_id)
      << ",\"machine_id\":" << q(call.machine_id)
      << ",\"phase\":" << q(call.phase)
      << ",\"begin_offset\":" << call.begin_offset
      << ",\"begin_end_offset\":" << call.begin_end_offset
      << ",\"last_byte_end\":" << call.last_byte_end
      << ",\"first_chunk\":" << chunk_json(call.first_chunk)
      << ",\"state_before\":" << q(call.state_before)
      << ",\"state_after\":" << q(call.state_after)
      << ",\"terminal_kind\":" << q(call.terminal_kind)
      << ",\"terminal_reason\":" << q(call.terminal_reason)
      << ",\"terminal_offset\":" << call.terminal_offset
      << ",\"terminal_end_offset\":" << call.terminal_end_offset
      << ",\"decision_chunk\":" << chunk_json(call.decision_chunk)
      << ",\"byte_range\":" << range_json(call.byte_range)
      << ",\"tail_truncated\":" << (call.tail_truncated ? "true" : "false")
      << ",\"rejection\":";
  if (call.rejection.has_value()) {
    out << rejection_json(*call.rejection);
  } else {
    out << "null";
  }

  out << ",\"parameters\":[";
  for (std::size_t i = 0; i < call.parameters.size(); ++i) {
    if (i) out << ',';
    out << parameter_json(call.parameters[i]);
  }
  out << "],\"commands\":[";
  for (std::size_t i = 0; i < call.commands.size(); ++i) {
    if (i) out << ',';
    out << command_json(call.commands[i]);
  }
  out << "],\"rejected_fragment_count\":" << call.rejected_fragment_count
      << ",\"rejected_ranges\":[";
  for (std::size_t i = 0; i < call.rejected_ranges.size(); ++i) {
    if (i) out << ',';
    out << range_json(call.rejected_ranges[i]);
  }
  out << "]}";
  return out.str();
}

std::string render_dispatch_line(const DispatchEntry& entry) {
  std::ostringstream out;
  out << '{'
      << "\"order\":" << entry.order
      << ",\"command_id\":" << q(entry.command_id)
      << ",\"call_id\":" << q(entry.call_id)
      << ",\"command_sequence\":" << entry.command_sequence
      << ",\"type\":" << q(entry.type)
      << ",\"target\":" << q(entry.target)
      << ",\"payload\":" << q(entry.payload)
      << ",\"call_close_offset\":" << entry.call_close_offset
      << ",\"command_offset\":" << entry.command_offset
      << ",\"decision_chunk\":" << chunk_json(entry.decision_chunk)
      << '}';
  return out.str();
}

std::string render_rejected_line(const RejectedFragment& fragment) {
  std::ostringstream out;
  out << '{'
      << "\"index\":" << fragment.index
      << ",\"record_type\":" << q(fragment.record_type)
      << ",\"call_id\":" << q(fragment.call_id)
      << ",\"reason\":" << q(fragment.reason)
      << ",\"bytes\":" << range_json(fragment.bytes)
      << ",\"chunk\":" << chunk_json(fragment.chunk)
      << '}';
  return out.str();
}

std::string render_summary_json(const AdjudicationResult& result, const std::string& label,
                                const std::string& chunk_mode, const std::string& input_path,
                                const std::string& chunks_dir, std::int64_t ledger_bytes,
                                std::int64_t dispatch_bytes, std::int64_t rejected_bytes,
                                std::int64_t peak_rss_kib, double wall_ms) {
  const Counts& c = result.counts;
  std::ostringstream out;
  out << '{'
      << "\"protocol\":" << q(result.protocol)
      << ",\"label\":" << q(label)
      << ",\"chunk_mode\":" << q(chunk_mode)
      << ",\"input\":" << q(input_path)
      << ",\"chunks_dir\":" << q(chunks_dir)
      << ",\"input_bytes\":" << result.input_bytes
      << ",\"chunk_count\":" << result.chunk_count
      << ",\"error_effective_offset\":";
  if (result.error_effective_offset.has_value()) {
    out << *result.error_effective_offset;
  } else {
    out << "null";
  }
  out << ",\"error\":";
  if (result.has_error) {
    out << '{';
    out << "\"code\":" << q(result.error.code)
        << ",\"category\":" << q(result.error.category)
        << ",\"message\":" << q(result.error.message)
        << ",\"target_call_id\":" << q(result.error.target_call_id)
        << ",\"offset\":" << result.error.offset
        << ",\"end\":" << result.error.end
        << ",\"chunk\":" << chunk_json(result.error.chunk);
    out << '}';
  } else {
    out << "null";
  }

  const TailInfo& tail = result.tail;
  out << ",\"tail\":{"
      << "\"present\":" << (tail.present ? "true" : "false")
      << ",\"offset\":" << tail.offset
      << ",\"end\":" << tail.end
      << ",\"length\":" << tail.length
      << ",\"record_type\":" << q(tail.record_type)
      << ",\"call_id\":" << q(tail.call_id)
      << ",\"encoding_hint\":" << q(tail.encoding_hint)
      << ",\"truncation_kind\":" << q(tail.truncation_kind)
      << ",\"chunk\":" << chunk_json(tail.chunk)
      << '}';

  out << ",\"counts\":{"
      << "\"bytes\":" << c.bytes
      << ",\"chunks\":" << c.chunks
      << ",\"complete_lines\":" << c.complete_lines
      << ",\"call_ids\":" << c.call_ids
      << ",\"closed_delivered\":" << c.closed_delivered
      << ",\"error_rejected\":" << c.error_rejected
      << ",\"eof_incomplete\":" << c.eof_incomplete
      << ",\"post_error_rejected\":" << c.post_error_rejected
      << ",\"dispatch_commands\":" << c.dispatch_commands
      << ",\"rejected_fragments\":" << c.rejected_fragments
      << ",\"filler_markers\":" << c.filler_markers
      << ",\"heartbeat_markers\":" << c.heartbeat_markers
      << '}';

  out << ",\"ledger_bytes\":" << ledger_bytes
      << ",\"dispatch_bytes\":" << dispatch_bytes
      << ",\"rejected_bytes\":" << rejected_bytes
      << ",\"account_bytes\":" << (ledger_bytes + dispatch_bytes + rejected_bytes)
      << ",\"peak_rss_kib\":" << peak_rss_kib
      << ",\"wall_ms\":" << std::fixed << std::setprecision(6) << wall_ms
      << '}';
  return out.str();
}

}  // namespace ldf
