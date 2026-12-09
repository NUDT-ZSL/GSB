#pragma once

#include "ocean/types.hpp"

#include <iosfwd>
#include <cstddef>
#include <cstdint>
#include <memory>
#include <string>
#include <vector>

namespace ocean {

enum class ChunkMode {
  Byte = 0,
  HalfLabel = 1,
  Utf8Break = 2,
  BurstLarge = 3,
  WholeDocument = 4,
};

const char* chunkModeName(ChunkMode mode);
bool parseChunkMode(std::string_view name, ChunkMode& mode);

// Incremental, allocation-light attribution kernel.
//
// Byte offsets are absolute zero-based offsets in the complete mixed stream.
// feed() may be called with arbitrary boundaries, including zero-length chunks
// and chunks ending inside UTF-8 sequences or escape sequences.
class StreamingAttributor {
 public:
  explicit StreamingAttributor(AccountSink& sink);

  void feed(const char* data, std::size_t size);
  void feed(std::string_view chunk) { feed(chunk.data(), chunk.size()); }
  void finish();

  uint64_t bytesProcessed() const { return offset_; }
  uint64_t recordsEmitted() const { return emitted_; }
  std::size_t pendingObjectCount() const;
  void collectPending(std::vector<PendingView>& out) const;
  void collectPendingIdentities(std::vector<PendingIdentity>& out) const;

  bool hasError() const { return !error_.empty(); }
  const std::string& error() const { return error_; }

 private:
  enum class LexState {
    Structural,
    KeyString,
    ValueString,
    NumberToken,
    LiteralToken,
  };

  enum class FramePhase {
    Key,
    Colon,
    Value,
    AfterValue,
  };

  struct Frame {
    bool is_object = false;
    uint64_t object_id = 0;
    uint32_t doc_index = 0;
    uint32_t depth = 0;
    uint64_t open_offset = 0;
    KeySpan key_token;
    KeySpan key_content;
    std::string key_raw;
    std::string key_text;
    std::string path;
    std::string role;
    FramePhase phase = FramePhase::Key;
    uint32_t next_array_index = 0;
  };

  AccountSink& sink_;
  std::vector<Frame> stack_;

  uint64_t offset_ = 0;
  uint64_t next_object_id_ = 1;
  uint64_t emitted_ = 0;
  uint32_t doc_index_ = 0;

  std::size_t marker_match_ = 0;

  LexState lex_ = LexState::Structural;
  bool string_escape_ = false;
  uint64_t string_quote_offset_ = 0;
  bool string_is_key_ = false;
  std::string key_buffer_;

  KeySpan pending_key_token_;
  KeySpan pending_key_content_;
  std::string pending_key_raw_;
  std::string pending_key_text_;
  std::string pending_key_path_;

  bool finished_ = false;
  std::string error_;

  void processByte(uint64_t position, unsigned char byte);
  void handleGapByte(uint64_t position, unsigned char byte);
  void handleStructuralByte(uint64_t position, unsigned char byte);
  void handleStringByte(uint64_t position, unsigned char byte);
  void handleTokenContinuation(unsigned char byte);

  void beginScalarToken(unsigned char first);
  void pushObject(uint64_t position, const KeySpan& key_token,
                  const KeySpan& key_content, std::string key_raw,
                  std::string key_text, std::string path, std::string role);
  void pushArray(uint64_t position, const KeySpan& key_token,
                 const KeySpan& key_content, std::string key_raw,
                 std::string key_text, std::string path, std::string role);
  void closeObject(uint64_t close_position);
  void closeArray();
  void emitObject(const Frame& frame, uint64_t close_position, EndType end_type);
  void setParentAfterValue();
  void setError(std::string message);
};

// Streaming chunk schedule. Half-label and UTF-8 plans scan only byte offsets
// and retain a compact cut list; Byte and Burst plans are generated on demand.
class ChunkScheduler {
 public:
  ChunkScheduler(ChunkMode mode, uint64_t total_bytes, uint64_t seed);

  static ChunkScheduler forPath(const std::string& path, ChunkMode mode, uint64_t seed);

  std::size_t nextLength(uint64_t current_position, std::istream* input = nullptr);
  std::size_t chunkCountEstimate() const { return chunk_count_; }
  uint64_t totalBytes() const { return total_bytes_; }
  uint64_t specialBoundaryCount() const { return special_boundaries_; }

 private:
  ChunkMode mode_;
  uint64_t total_bytes_;
  uint64_t seed_;
  uint64_t rng_state_;
  uint64_t chunk_index_ = 0;
  std::size_t chunk_count_ = 0;
  uint64_t special_boundaries_ = 0;

  uint64_t splitmix64();
};

struct PipelineStats {
  uint64_t input_bytes = 0;
  uint64_t chunks = 0;
  uint64_t records = 0;
  uint64_t pending_final = 0;
  uint64_t feed_ns = 0;
  uint64_t wall_ns = 0;
  uint64_t peak_rss_kb = 0;
};

// Runs a file through the kernel using the requested split mode.
// If records_sink is non-null, records are delivered to it.
// If jsonl_path is non-empty, a JsonlAccountSink is created and owned.
PipelineStats runFilePipeline(const std::string& input_path, ChunkMode mode,
                              uint64_t seed, AccountSink* external_sink,
                              const std::string& jsonl_path,
                              std::vector<PendingView>* final_pending = nullptr,
                              bool measure_feed_time = false);

}  // namespace ocean
