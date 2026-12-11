#include "ldf/adjudicator.hpp"

#include <algorithm>
#include <cstdlib>
#include <stdexcept>

namespace ldf {

StreamAdjudicator::StreamAdjudicator() = default;

CallRecord& StreamAdjudicator::ensure_call(const std::string& call_id) {
  auto it = call_index_.find(call_id);
  if (it != call_index_.end()) return calls_[it->second];
  CallRecord call;
  call.call_id = call_id;
  calls_.push_back(std::move(call));
  call_index_[call_id] = calls_.size() - 1;
  return calls_.back();
}

CallRecord& StreamAdjudicator::ensure_post_error_call(const std::string& call_id,
                                                      const ByteRange& range,
                                                      const ChunkInfo& chunk,
                                                      const std::string& reason) {
  auto it = call_index_.find(call_id);
  if (it != call_index_.end()) return calls_[it->second];

  CallRecord call;
  call.call_id = call_id;
  call.begin_offset = range.start;
  call.begin_end_offset = range.start;
  call.last_byte_end = range.start;
  call.first_chunk = chunk;
  call.state_before = "not_admitted";
  call.state_after = "rejected_after_error";
  call.terminal_kind = "post_error_rejected";
  call.terminal_reason = reason;
  call.terminal_offset = range.start;
  call.terminal_end_offset = range.end;
  call.decision_chunk = chunk;
  call.byte_range = range;
  calls_.push_back(std::move(call));
  call_index_[call_id] = calls_.size() - 1;
  return calls_.back();
}

void StreamAdjudicator::reject_after_error(const std::string& record_type,
                                          const std::string& call_id,
                                          const ByteRange& range,
                                          const ChunkInfo& chunk,
                                          const std::string& reason) {
  RejectedFragment fragment;
  fragment.index = rejected_index_++;
  fragment.record_type = record_type;
  fragment.call_id = call_id;
  fragment.reason = reason;
  fragment.bytes = range;
  fragment.chunk = chunk;
  rejected_.push_back(std::move(fragment));

  if (call_id.empty()) return;
  auto it = call_index_.find(call_id);
  if (it == call_index_.end()) {
    CallRecord& call = ensure_post_error_call(call_id, range, chunk, reason);
    call.rejected_fragment_count = 1;
    call.rejected_ranges.push_back(range);
  } else {
    CallRecord& call = calls_[it->second];
    call.rejected_fragment_count += 1;
    call.rejected_ranges.push_back(range);
  }
}

void StreamAdjudicator::feed(std::string_view data, const ChunkInfo& chunk) {
  total_bytes_ += static_cast<std::int64_t>(data.size());
  ++chunk_count_;
  last_chunk_ = chunk;
  pending_.append(data.data(), data.size());

  std::size_t line_begin = 0;
  while (true) {
    const std::size_t newline = pending_.find('\n', line_begin);
    if (newline == std::string::npos) break;

    const std::int64_t line_start =
        pending_start_ + static_cast<std::int64_t>(line_begin);
    const std::string line = pending_.substr(line_begin, newline - line_begin);
    const ByteRange range{line_start, line_start + static_cast<std::int64_t>(line.size()) + 1};

    process_complete_line(line, range, chunk);
    ++complete_lines_;
    line_begin = newline + 1;
  }

  if (line_begin > 0) {
    pending_.erase(0, line_begin);
    pending_start_ += static_cast<std::int64_t>(line_begin);
  }
}

void StreamAdjudicator::process_complete_line(std::string_view line, const ByteRange& range,
                                              const ChunkInfo& chunk) {
  const std::vector<std::string> fields = split_tab(line);
  if (fields.empty() || fields[0].empty()) return;

  const std::string& type = fields[0];
  if (type == "LDF/1") return;
  if (type == "FILL") {
    ++filler_markers_;
    return;
  }
  if (type == "HB") {
    ++heartbeat_markers_;
    return;
  }
  if (type == "ERR") {
    handle_error(fields, range, chunk);
    return;
  }
  if (type == "CALL") {
    handle_call(fields, range, chunk);
    return;
  }
  if (type == "PARAM") {
    handle_param(fields, range, chunk);
    return;
  }
  if (type == "CMD") {
    handle_command(fields, range, chunk);
    return;
  }
}

void StreamAdjudicator::process_partial_line(std::string_view line, const ByteRange& range,
                                             const ChunkInfo& chunk) {
  const std::vector<std::string> fields = split_tab(line);
  if (fields.empty() || fields[0].empty()) return;

  tail_.present = true;
  tail_.offset = range.start;
  tail_.end = range.end;
  tail_.length = range.end - range.start;
  tail_.chunk = chunk;
  tail_.record_type = fields[0];
  if (fields.size() > 1) tail_.call_id = fields[1];

  std::string raw_value;
  if (fields[0] == "PARAM" && fields.size() >= 5) {
    tail_.encoding_hint = fields[4];
    if (fields.size() >= 6) raw_value = split_tsv_field(fields, 5);
    if (tail_.encoding_hint == "json-string" && looks_like_truncated_json_escape(raw_value)) {
      tail_.truncation_kind = "json_escape_sequence";
    } else {
      tail_.truncation_kind = "truncated_record";
    }
  }

  if (error_seen_ && range.start >= cutoff_offset_) {
    const std::string reason = tail_.truncation_kind == "json_escape_sequence"
                                   ? "truncated_fragment_after_error_effective_point"
                                   : "fragment_arrived_after_error_effective_point";
    reject_after_error(fields[0], tail_.call_id, range, chunk, reason);
    return;
  }

  if (tail_.call_id.empty()) return;
  auto it = call_index_.find(tail_.call_id);
  if (it == call_index_.end()) return;
  CallRecord& call = calls_[it->second];
  call.tail_truncated = true;
  if (call.terminal_kind.empty()) {
    call.state_after = "incomplete_tail";
    call.terminal_kind = "eof_incomplete";
    call.terminal_reason = "stream_ended_inside_truncated_record";
    call.terminal_offset = range.start;
    call.terminal_end_offset = range.end;
    call.decision_chunk = chunk;
    call.byte_range.end = range.end;
  }
}

void StreamAdjudicator::handle_error(const std::vector<std::string>& fields,
                                    const ByteRange& range, const ChunkInfo& chunk) {
  if (fields.size() < 5) throw std::runtime_error("malformed LDF error frame");

  error_.code = fields[1];
  error_.category = fields[2];
  error_.target_call_id = fields[3];
  error_.message = split_tsv_field(fields, 4);
  error_.offset = range.start;
  error_.end = range.end;
  error_.chunk = chunk;
  error_seen_ = true;
  cutoff_offset_ = range.start;

  const Rejection rejection{error_.code, error_.category, error_.message,
                            error_.target_call_id, error_.offset, error_.end};
  for (CallRecord& call : calls_) {
    if (call.state_before == "open" && call.state_after == "open" &&
        call.terminal_kind.empty()) {
      call.state_after = "rejected_error_cutoff";
      call.terminal_kind = "error_rejected";
      call.terminal_reason = "in_flight_at_error_effective_offset";
      call.terminal_offset = error_.offset;
      call.terminal_end_offset = error_.end;
      call.decision_chunk = chunk;
      call.rejection = rejection;
    }
  }
}

void StreamAdjudicator::handle_call(const std::vector<std::string>& fields,
                                    const ByteRange& range, const ChunkInfo& chunk) {
  if (fields.size() < 2) throw std::runtime_error("malformed LDF CALL record");
  const std::string& action = fields[1];
  const std::string call_id = fields.size() > 2 ? fields[2] : std::string();

  if (error_seen_ && range.start >= cutoff_offset_) {
    reject_after_error("CALL", call_id, range, chunk,
                       "fragment_arrived_after_error_effective_point");
    return;
  }

  if (action == "BEGIN") {
    if (fields.size() < 7) throw std::runtime_error("malformed LDF CALL BEGIN record");
    CallRecord& call = ensure_call(call_id);
    if (call.begin_offset == 0) {
      call.begin_offset = range.start;
      call.begin_end_offset = range.end;
      call.first_chunk = chunk;
      call.byte_range.start = range.start;
    }
    if (call.recipe_id.empty()) call.recipe_id = fields[3];
    if (call.machine_id.empty()) call.machine_id = fields[4];
    if (call.phase.empty()) call.phase = fields[5];
    call.last_byte_end = range.end;
    call.byte_range.end = range.end;
    return;
  }

  if (action == "END") {
    auto it = call_index_.find(call_id);
    if (it == call_index_.end()) {
      CallRecord& call = ensure_call(call_id);
      call.begin_offset = range.start;
      call.begin_end_offset = range.end;
      call.first_chunk = chunk;
      call.byte_range.start = range.start;
    }
    CallRecord& call = calls_[call_index_.at(call_id)];
    if (call.terminal_kind.empty() && call.state_after == "open") {
      call.state_before = "open";
      call.state_after = "closed_delivered";
      call.terminal_kind = "closed_delivered";
      call.terminal_reason = "call_end_marker_before_error_cutoff";
      call.terminal_offset = range.start;
      call.terminal_end_offset = range.end;
      call.decision_chunk = chunk;
      call.last_byte_end = range.end;
      call.byte_range.end = range.end;

      std::sort(call.commands.begin(), call.commands.end(),
                [](const Command& left, const Command& right) {
                  return left.sequence < right.sequence;
                });
      for (Command& command : call.commands) {
        command.dispatched = true;
        DispatchEntry entry;
        entry.order = static_cast<int>(dispatch_.size()) + 1;
        entry.command_id = command.command_id;
        entry.call_id = command.call_id;
        entry.command_sequence = command.sequence;
        entry.type = command.type;
        entry.target = command.target;
        entry.payload = command.payload;
        entry.call_close_offset = range.start;
        entry.command_offset = command.offset;
        entry.decision_chunk = chunk;
        dispatch_.push_back(std::move(entry));
      }
    }
    return;
  }
}

void StreamAdjudicator::handle_param(const std::vector<std::string>& fields,
                                     const ByteRange& range, const ChunkInfo& chunk) {
  if (fields.size() < 6) throw std::runtime_error("malformed LDF PARAM record");
  const std::string call_id = fields[1];

  if (error_seen_ && range.start >= cutoff_offset_) {
    reject_after_error("PARAM", call_id, range, chunk,
                       "fragment_arrived_after_error_effective_point");
    return;
  }

  CallRecord& call = ensure_call(call_id);
  Parameter parameter;
  parameter.segment_id = fields[2];
  parameter.key = fields[3];
  parameter.encoding = fields[4];
  parameter.value = split_tsv_field(fields, 5);
  if (parameter.encoding == "json-string") {
    parameter.value = decode_json_string_literal(parameter.value);
  }
  parameter.offset = range.start;
  parameter.end = range.end;
  call.parameters.push_back(std::move(parameter));
  call.last_byte_end = range.end;
  call.byte_range.end = range.end;
}

void StreamAdjudicator::handle_command(const std::vector<std::string>& fields,
                                       const ByteRange& range, const ChunkInfo& chunk) {
  if (fields.size() < 7) throw std::runtime_error("malformed LDF CMD record");
  const std::string call_id = fields[1];

  if (error_seen_ && range.start >= cutoff_offset_) {
    reject_after_error("CMD", call_id, range, chunk,
                       "fragment_arrived_after_error_effective_point");
    return;
  }

  CallRecord& call = ensure_call(call_id);
  Command command;
  command.call_id = call_id;
  command.sequence = std::atoi(fields[2].c_str());
  command.command_id = call_id + "#CMD#" + std::to_string(command.sequence);
  command.type = fields[3];
  command.target = fields[4];
  command.payload = split_tsv_field(fields, 6);
  command.offset = range.start;
  command.end = range.end;
  call.commands.push_back(std::move(command));
  call.last_byte_end = range.end;
  call.byte_range.end = range.end;
}

void StreamAdjudicator::seal_open_calls_at_eof(const ChunkInfo& chunk) {
  for (CallRecord& call : calls_) {
    if (!call.terminal_kind.empty()) continue;
    call.state_before = call.state_before.empty() ? "open" : call.state_before;
    call.state_after = "incomplete_tail";
    call.terminal_kind = "eof_incomplete";
    call.terminal_reason = "stream_ended_without_call_end_marker";
    call.terminal_offset = call.last_byte_end;
    call.terminal_end_offset = call.last_byte_end;
    call.decision_chunk = chunk;
    call.byte_range.end = std::max(call.byte_range.end, call.last_byte_end);
  }
}

AdjudicationResult StreamAdjudicator::finish() {
  if (!pending_.empty()) {
    const ByteRange range{pending_start_, total_bytes_};
    process_partial_line(pending_, range, last_chunk_);
  }
  seal_open_calls_at_eof(last_chunk_);

  AdjudicationResult result;
  result.input_bytes = total_bytes_;
  result.chunk_count = chunk_count_;
  result.has_error = error_seen_;
  result.error = error_;
  if (error_seen_) result.error_effective_offset = cutoff_offset_;
  result.tail = tail_;
  result.calls = std::move(calls_);
  result.dispatch = std::move(dispatch_);
  result.rejected = std::move(rejected_);

  Counts& counts = result.counts;
  counts.bytes = result.input_bytes;
  counts.chunks = result.chunk_count;
  counts.complete_lines = complete_lines_;
  counts.call_ids = static_cast<std::int64_t>(result.calls.size());
  counts.dispatch_commands = static_cast<std::int64_t>(result.dispatch.size());
  counts.rejected_fragments = static_cast<std::int64_t>(result.rejected.size());
  counts.filler_markers = filler_markers_;
  counts.heartbeat_markers = heartbeat_markers_;
  for (const CallRecord& call : result.calls) {
    if (call.state_after == "closed_delivered") ++counts.closed_delivered;
    if (call.terminal_kind == "error_rejected") ++counts.error_rejected;
    if (call.terminal_kind == "eof_incomplete") ++counts.eof_incomplete;
    if (call.terminal_kind == "post_error_rejected") ++counts.post_error_rejected;
  }
  return result;
}

}  // namespace ldf
