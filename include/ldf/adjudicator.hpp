#pragma once

#include <cstddef>
#include <cstdint>
#include <optional>
#include <string>
#include <unordered_map>
#include <vector>

namespace ldf {

struct ChunkInfo {
  std::int64_t index = 0;
  std::int64_t start = 0;
  std::int64_t end = 0;
};

struct ByteRange {
  std::int64_t start = 0;
  std::int64_t end = 0;
};

struct Parameter {
  std::string segment_id;
  std::string key;
  std::string encoding;
  std::string value;
  std::int64_t offset = 0;
  std::int64_t end = 0;
};

struct Command {
  int sequence = 0;
  std::string command_id;
  std::string call_id;
  std::string type;
  std::string target;
  std::string payload;
  std::int64_t offset = 0;
  std::int64_t end = 0;
  bool dispatched = false;
};

struct Rejection {
  std::string code;
  std::string category;
  std::string message;
  std::string target_call_id;
  std::int64_t offset = 0;
  std::int64_t end = 0;
};

struct ErrorFrame : Rejection {
  ChunkInfo chunk;
};

struct RejectedFragment {
  int index = 0;
  std::string record_type;
  std::string call_id;
  std::string reason;
  ByteRange bytes;
  ChunkInfo chunk;
};

struct DispatchEntry {
  int order = 0;
  std::string command_id;
  std::string call_id;
  int command_sequence = 0;
  std::string type;
  std::string target;
  std::string payload;
  std::int64_t call_close_offset = 0;
  std::int64_t command_offset = 0;
  ChunkInfo decision_chunk;
};

struct CallRecord {
  std::string call_id;
  std::string recipe_id;
  std::string machine_id;
  std::string phase;
  std::int64_t begin_offset = 0;
  std::int64_t begin_end_offset = 0;
  std::int64_t last_byte_end = 0;
  ChunkInfo first_chunk;
  std::string state_before = "open";
  std::string state_after = "open";
  std::string terminal_kind;
  std::string terminal_reason;
  std::int64_t terminal_offset = 0;
  std::int64_t terminal_end_offset = 0;
  ChunkInfo decision_chunk;
  ByteRange byte_range;
  bool tail_truncated = false;
  std::optional<Rejection> rejection;
  std::vector<Parameter> parameters;
  std::vector<Command> commands;
  int rejected_fragment_count = 0;
  std::vector<ByteRange> rejected_ranges;
};

struct TailInfo {
  bool present = false;
  std::int64_t offset = 0;
  std::int64_t end = 0;
  std::int64_t length = 0;
  std::string record_type;
  std::string call_id;
  std::string encoding_hint;
  std::string truncation_kind;
  ChunkInfo chunk;
};

struct Counts {
  std::int64_t bytes = 0;
  std::int64_t chunks = 0;
  std::int64_t complete_lines = 0;
  std::int64_t call_ids = 0;
  std::int64_t closed_delivered = 0;
  std::int64_t error_rejected = 0;
  std::int64_t eof_incomplete = 0;
  std::int64_t post_error_rejected = 0;
  std::int64_t dispatch_commands = 0;
  std::int64_t rejected_fragments = 0;
  std::int64_t filler_markers = 0;
  std::int64_t heartbeat_markers = 0;
};

struct AdjudicationResult {
  std::string protocol = "LDF/1";
  std::int64_t input_bytes = 0;
  std::int64_t chunk_count = 0;
  bool has_error = false;
  ErrorFrame error;
  std::optional<std::int64_t> error_effective_offset;
  TailInfo tail;
  std::vector<CallRecord> calls;
  std::vector<DispatchEntry> dispatch;
  std::vector<RejectedFragment> rejected;
  Counts counts;
};

class StreamAdjudicator {
 public:
  StreamAdjudicator();

  void feed(std::string_view data, const ChunkInfo& chunk);
  AdjudicationResult finish();

 private:
  void process_complete_line(std::string_view line, const ByteRange& range,
                             const ChunkInfo& chunk);
  void process_partial_line(std::string_view line, const ByteRange& range,
                            const ChunkInfo& chunk);
  void handle_call(const std::vector<std::string>& fields, const ByteRange& range,
                   const ChunkInfo& chunk);
  void handle_param(const std::vector<std::string>& fields, const ByteRange& range,
                   const ChunkInfo& chunk);
  void handle_command(const std::vector<std::string>& fields, const ByteRange& range,
                      const ChunkInfo& chunk);
  void handle_error(const std::vector<std::string>& fields, const ByteRange& range,
                     const ChunkInfo& chunk);
  void reject_after_error(const std::string& record_type, const std::string& call_id,
                          const ByteRange& range, const ChunkInfo& chunk,
                          const std::string& reason);
  CallRecord& ensure_call(const std::string& call_id);
  CallRecord& ensure_post_error_call(const std::string& call_id, const ByteRange& range,
                                     const ChunkInfo& chunk, const std::string& reason);
  void seal_open_calls_at_eof(const ChunkInfo& chunk);

  std::string pending_;
  std::int64_t pending_start_ = 0;
  std::int64_t total_bytes_ = 0;
  std::int64_t chunk_count_ = 0;
  std::int64_t complete_lines_ = 0;
  std::int64_t filler_markers_ = 0;
  std::int64_t heartbeat_markers_ = 0;
  ChunkInfo last_chunk_;

  std::vector<CallRecord> calls_;
  std::unordered_map<std::string, std::size_t> call_index_;
  std::vector<DispatchEntry> dispatch_;
  std::vector<RejectedFragment> rejected_;
  int rejected_index_ = 0;

  bool error_seen_ = false;
  std::int64_t cutoff_offset_ = -1;
  ErrorFrame error_;
  TailInfo tail_;
};

std::string split_tsv_field(const std::vector<std::string>& fields, std::size_t index,
                            const std::string& separator = "\t");
std::vector<std::string> split_tab(std::string_view line);
std::string decode_json_string_literal(std::string_view raw);
bool looks_like_truncated_json_escape(std::string_view value);

}  // namespace ldf
