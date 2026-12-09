#include "ocean/attribution.hpp"

#include "ocean/json_sink.hpp"

#include <algorithm>
#include <chrono>
#include <cctype>
#include <cstring>
#include <fstream>
#include <memory>
#include <stdexcept>
#include <utility>

namespace ocean {

const char* chunkModeName(ChunkMode mode) {
  switch (mode) {
    case ChunkMode::Byte: return "byte";
    case ChunkMode::HalfLabel: return "half_label";
    case ChunkMode::Utf8Break: return "utf8_break";
    case ChunkMode::BurstLarge: return "burst_large";
    case ChunkMode::WholeDocument: return "whole_document";
  }
  return "unknown";
}

bool parseChunkMode(std::string_view name, ChunkMode& mode) {
  if (name == "byte" || name == "bytewise") { mode = ChunkMode::Byte; return true; }
  if (name == "half_label" || name == "half-label") { mode = ChunkMode::HalfLabel; return true; }
  if (name == "utf8_break" || name == "utf8" || name == "multibyte") {
    mode = ChunkMode::Utf8Break; return true;
  }
  if (name == "burst_large" || name == "burst") { mode = ChunkMode::BurstLarge; return true; }
  if (name == "whole_document" || name == "whole") { mode = ChunkMode::WholeDocument; return true; }
  return false;
}

namespace {

bool isJsonWhitespace(unsigned char c) {
  return c == ' ' || c == '\t' || c == '\n' || c == '\r';
}

bool isScalarTokenContinuation(unsigned char c) {
  return (c >= '0' && c <= '9') || (c >= 'a' && c <= 'z') ||
         (c >= 'A' && c <= 'Z') || c == '-' || c == '+' || c == '.' || c == 'e' || c == 'E';
}

uint32_t utf8SequenceLength(unsigned char first) {
  if ((first & 0x80) == 0) return 1;
  if ((first & 0xe0) == 0xc0) return 2;
  if ((first & 0xf0) == 0xe0) return 3;
  if ((first & 0xf8) == 0xf0) return 4;
  return 0;
}

}  // namespace

StreamingAttributor::StreamingAttributor(AccountSink& sink) : sink_(sink) {}

void StreamingAttributor::feed(const char* data, std::size_t size) {
  if (!error_.empty() || finished_) return;
  for (std::size_t i = 0; i < size; ++i) {
    processByte(offset_, static_cast<unsigned char>(data[i]));
    ++offset_;
    if (!error_.empty()) break;
  }
}

void StreamingAttributor::finish() {
  if (finished_) return;
  finished_ = true;
  if (error_.empty()) {
    for (const Frame& frame : stack_) {
      if (frame.is_object) {
        emitObject(frame, kInvalidOffset, EndType::UnexpectedEof);
      }
    }
  }
}

std::size_t StreamingAttributor::pendingObjectCount() const {
  std::size_t count = 0;
  for (const Frame& frame : stack_) {
    if (frame.is_object) ++count;
  }
  return count;
}

void StreamingAttributor::collectPending(std::vector<PendingView>& out) const {
  out.clear();
  for (const Frame& frame : stack_) {
    if (!frame.is_object) continue;
    PendingView view;
    view.object_id = frame.object_id;
    view.doc_index = frame.doc_index;
    view.depth = frame.depth;
    view.key_token = frame.key_token;
    view.key_content = frame.key_content;
    view.open_offset = frame.open_offset;
    view.key_raw = frame.key_raw;
    view.key_text = frame.key_text;
    view.key_path = frame.path;
    view.key_role = frame.role;
    out.push_back(std::move(view));
  }
}

void StreamingAttributor::collectPendingIdentities(std::vector<PendingIdentity>& out) const {
  out.clear();
  for (const Frame& frame : stack_) {
    if (!frame.is_object) continue;
    PendingIdentity identity;
    identity.object_id = frame.object_id;
    identity.doc_index = frame.doc_index;
    identity.depth = frame.depth;
    identity.key_token = frame.key_token;
    identity.key_content = frame.key_content;
    identity.open_offset = frame.open_offset;
    out.push_back(identity);
  }
}

void StreamingAttributor::setError(std::string message) {
  error_ = std::move(message);
}

void StreamingAttributor::processByte(uint64_t position, unsigned char byte) {
  if (lex_ == LexState::KeyString || lex_ == LexState::ValueString) {
    handleStringByte(position, byte);
    return;
  }
  if (lex_ == LexState::NumberToken || lex_ == LexState::LiteralToken) {
    if (isScalarTokenContinuation(byte)) return;
    lex_ = LexState::Structural;
  }

  if (stack_.empty()) {
    handleGapByte(position, byte);
  } else {
    handleStructuralByte(position, byte);
  }
}

void StreamingAttributor::handleGapByte(uint64_t position, unsigned char byte) {
  const std::string marker = kDocumentEndMarker;
  if (marker_match_ < marker.size() && byte == static_cast<unsigned char>(marker[marker_match_])) {
    ++marker_match_;
    if (marker_match_ == marker.size()) {
      ++doc_index_;
      marker_match_ = 0;
    }
    return;
  }

  marker_match_ = 0;
  if (isJsonWhitespace(byte)) return;
  if (byte == '{') {
    KeySpan root_key{position, position};
    pushObject(position, root_key, KeySpan{position, position},
               std::string(), std::string(), "$", "document_root");
    return;
  }
  setError("unexpected byte outside document at offset " + std::to_string(position) +
           ": 0x" + [&] { char buf[4]; std::snprintf(buf, sizeof(buf), "%02x", byte); return std::string(buf); }());
}

void StreamingAttributor::handleStringByte(uint64_t position, unsigned char byte) {
  const bool key_string = lex_ == LexState::KeyString;
  if (string_escape_) {
    string_escape_ = false;
    if (key_string) key_buffer_.push_back(static_cast<char>(byte));
    return;
  }
  if (byte == '\\') {
    string_escape_ = true;
    if (key_string) key_buffer_.push_back('\\');
    return;
  }
  if (byte == '"') {
    if (key_string) {
      pending_key_token_ = KeySpan{string_quote_offset_, position + 1};
      pending_key_content_ = KeySpan{string_quote_offset_ + 1, position};
      pending_key_raw_ = key_buffer_;
      pending_key_text_.clear();
      pending_key_path_.clear();
      stack_.back().phase = FramePhase::Colon;
    } else if (!stack_.empty()) {
      stack_.back().phase = FramePhase::AfterValue;
    }
    lex_ = LexState::Structural;
    string_escape_ = false;
    return;
  }
  if (key_string) key_buffer_.push_back(static_cast<char>(byte));
}

void StreamingAttributor::beginScalarToken(unsigned char first) {
  if (!stack_.empty()) {
    Frame& top = stack_.back();
    if (top.is_object && top.phase == FramePhase::Value) {
      top.phase = FramePhase::AfterValue;
    } else if (!top.is_object && top.phase == FramePhase::Value) {
      top.phase = FramePhase::AfterValue;
    }
  }
  if (first == '-' || (first >= '0' && first <= '9')) {
    lex_ = LexState::NumberToken;
  } else {
    lex_ = LexState::LiteralToken;
  }
}

void StreamingAttributor::handleStructuralByte(uint64_t position, unsigned char byte) {
  if (isJsonWhitespace(byte)) return;

  if (byte == '"') {
    string_quote_offset_ = position;
    string_escape_ = false;
    key_buffer_.clear();
    const bool is_key = !stack_.empty() && stack_.back().is_object &&
                        stack_.back().phase == FramePhase::Key;
    string_is_key_ = is_key;
    lex_ = is_key ? LexState::KeyString : LexState::ValueString;
    return;
  }

  if (byte == '-' || (byte >= '0' && byte <= '9') || byte == 't' || byte == 'f' || byte == 'n') {
    beginScalarToken(byte);
    return;
  }

  if (byte == ':') {
    if (!stack_.empty() && stack_.back().is_object &&
        stack_.back().phase == FramePhase::Colon) {
      stack_.back().phase = FramePhase::Value;
    }
    return;
  }

  if (byte == ',') {
    if (stack_.empty()) return;
    Frame& top = stack_.back();
    if (top.is_object) {
      if (top.phase == FramePhase::AfterValue) top.phase = FramePhase::Key;
    } else {
      if (top.phase == FramePhase::AfterValue) top.phase = FramePhase::Value;
      ++top.next_array_index;
    }
    return;
  }

  if (byte == '{') {
    KeySpan key_token;
    KeySpan key_content;
    std::string key_raw;
    std::string key_text;
    std::string path;
    std::string role;

    Frame& parent = stack_.back();
    if (parent.is_object) {
      key_token = pending_key_token_;
      key_content = pending_key_content_;
      key_raw = pending_key_raw_;
      key_text = decodeJsonString(pending_key_raw_);
      path = parent.path + "/" + key_text;
      role = "member";
      parent.phase = FramePhase::AfterValue;
    } else {
      key_token = parent.key_token;
      key_content = parent.key_content;
      key_raw = parent.key_raw;
      key_text = parent.key_text;
      path = parent.path + "/" + std::to_string(parent.next_array_index);
      role = "array_element";
      parent.phase = FramePhase::AfterValue;
    }
    pushObject(position, key_token, key_content, std::move(key_raw),
               std::move(key_text), std::move(path), std::move(role));
    return;
  }

  if (byte == '[') {
    KeySpan key_token;
    KeySpan key_content;
    std::string key_raw;
    std::string key_text;
    std::string path;
    std::string role;

    Frame& parent = stack_.back();
    if (parent.is_object) {
      key_token = pending_key_token_;
      key_content = pending_key_content_;
      key_raw = pending_key_raw_;
      key_text = decodeJsonString(pending_key_raw_);
      path = parent.path + "/" + key_text;
      role = "member_array";
      parent.phase = FramePhase::AfterValue;
    } else {
      key_token = parent.key_token;
      key_content = parent.key_content;
      key_raw = parent.key_raw;
      key_text = parent.key_text;
      path = parent.path + "/" + std::to_string(parent.next_array_index);
      role = "array_nested";
      parent.phase = FramePhase::AfterValue;
    }
    pushArray(position, key_token, key_content, std::move(key_raw),
              std::move(key_text), std::move(path), std::move(role));
    return;
  }

  if (byte == '}') {
    if (stack_.empty() || !stack_.back().is_object) {
      setError("unexpected '}' at offset " + std::to_string(position));
      return;
    }
    closeObject(position);
    return;
  }

  if (byte == ']') {
    if (stack_.empty() || stack_.back().is_object) {
      setError("unexpected ']' at offset " + std::to_string(position));
      return;
    }
    closeArray();
    return;
  }

  setError("unexpected JSON byte 0x" + [&] {
             char buffer[4];
             std::snprintf(buffer, sizeof(buffer), "%02x", byte);
             return std::string(buffer);
           }() + " at offset " + std::to_string(position));
}

void StreamingAttributor::pushObject(uint64_t position, const KeySpan& key_token,
                                    const KeySpan& key_content, std::string key_raw,
                                    std::string key_text, std::string path,
                                    std::string role) {
  Frame frame;
  frame.is_object = true;
  frame.object_id = next_object_id_++;
  frame.doc_index = doc_index_;
  frame.depth = static_cast<uint32_t>(stack_.size() + 1);
  frame.open_offset = position;
  frame.key_token = key_token;
  frame.key_content = key_content;
  frame.key_raw = std::move(key_raw);
  frame.key_text = std::move(key_text);
  frame.path = std::move(path);
  frame.role = std::move(role);
  frame.phase = FramePhase::Key;
  stack_.push_back(std::move(frame));
}

void StreamingAttributor::pushArray(uint64_t position, const KeySpan& key_token,
                                   const KeySpan& key_content, std::string key_raw,
                                   std::string key_text, std::string path,
                                   std::string role) {
  Frame frame;
  frame.is_object = false;
  frame.doc_index = doc_index_;
  frame.depth = static_cast<uint32_t>(stack_.size() + 1);
  frame.open_offset = position;
  frame.key_token = key_token;
  frame.key_content = key_content;
  frame.key_raw = std::move(key_raw);
  frame.key_text = std::move(key_text);
  frame.path = std::move(path);
  frame.role = std::move(role);
  frame.phase = FramePhase::Value;
  stack_.push_back(std::move(frame));
}

void StreamingAttributor::closeObject(uint64_t close_position) {
  Frame frame = std::move(stack_.back());
  stack_.pop_back();
  emitObject(frame, close_position, EndType::MatchedBrace);
  lex_ = LexState::Structural;
  string_escape_ = false;
  if (stack_.empty()) marker_match_ = 0;
}

void StreamingAttributor::closeArray() {
  stack_.pop_back();
  lex_ = LexState::Structural;
  string_escape_ = false;
}

void StreamingAttributor::emitObject(const Frame& frame, uint64_t close_position,
                                    EndType end_type) {
  ObjectRecord record;
  record.object_id = frame.object_id;
  record.doc_index = frame.doc_index;
  record.depth = frame.depth;
  record.key_token = frame.key_token;
  record.key_content = frame.key_content;
  record.open_offset = frame.open_offset;
  record.close_offset = close_position;
  record.end_type = end_type;
  record.key_raw = frame.key_raw;
  record.key_text = frame.key_text;
  record.key_path = frame.path;
  record.key_role = frame.role;
  ++emitted_;
  sink_.emit(record);
}

ChunkScheduler::ChunkScheduler(ChunkMode mode, uint64_t total_bytes, uint64_t seed)
    : mode_(mode), total_bytes_(total_bytes), seed_(seed), rng_state_(seed) {}

ChunkScheduler ChunkScheduler::forPath(const std::string& path, ChunkMode mode, uint64_t seed) {
  uint64_t total = 0;
  {
    std::ifstream input(path, std::ios::binary | std::ios::ate);
    if (!input) throw std::runtime_error("cannot stat input: " + path);
    total = static_cast<uint64_t>(input.tellg());
  }
  return ChunkScheduler(mode, total, seed);
}

uint64_t ChunkScheduler::splitmix64() {
  uint64_t z = (rng_state_ += 0x9e3779b97f4a7c15ULL);
  z = (z ^ (z >> 30)) * 0xbf58476d1ce4e5b9ULL;
  z = (z ^ (z >> 27)) * 0x94d049bb133111ebULL;
  return z ^ (z >> 31);
}

std::size_t ChunkScheduler::nextLength(uint64_t current_position, std::istream* input) {
  if (current_position >= total_bytes_) return 0;
  const uint64_t remaining = total_bytes_ - current_position;

  if (mode_ == ChunkMode::Byte) {
    ++chunk_index_;
    ++chunk_count_;
    return 1;
  }

  if (mode_ == ChunkMode::WholeDocument) {
    chunk_count_ = 1;
    return static_cast<std::size_t>(remaining);
  }

  if (mode_ == ChunkMode::BurstLarge) {
    uint64_t random = splitmix64();
    uint64_t length;
    if (chunk_index_ % 11 == 0) {
      length = 1 + random % 16;
    } else {
      length = 131072 + random % (512 * 1024);
    }
    length = std::min<uint64_t>(length, remaining);
    ++chunk_index_;
    ++chunk_count_;
    return static_cast<std::size_t>(length);
  }

  if (mode_ == ChunkMode::HalfLabel) {
    // Label-scale fragments: 1..32 bytes. Boundaries repeatedly land inside
    // quoted namespace keys, escape sequences and multibyte key names.
    uint64_t length = 1 + splitmix64() % 32;
    length = std::min<uint64_t>(length, remaining);
    ++chunk_index_;
    ++chunk_count_;
    return static_cast<std::size_t>(length);
  }

  // Utf8Break: when a chunk starts on a multi-byte lead byte, cut inside that
  // sequence. Other boundaries use short deterministic blocks and may also
  // split sequences accidentally; the kernel handles every arbitrary cut.
  if (input != nullptr && input->good()) {
    int peeked = input->peek();
    if (peeked != std::char_traits<char>::eof()) {
      unsigned char first = static_cast<unsigned char>(peeked);
      uint32_t sequence_length = utf8SequenceLength(first);
      if (sequence_length >= 2) {
        uint64_t inside = sequence_length >= 3 ? sequence_length / 2 : 1;
        uint64_t length = std::min<uint64_t>(inside, remaining);
        ++special_boundaries_;
        ++chunk_index_;
        ++chunk_count_;
        return static_cast<std::size_t>(length);
      }
    }
  }

  uint64_t length = 32 + splitmix64() % 128;
  length = std::min<uint64_t>(length, remaining);
  ++chunk_index_;
  ++chunk_count_;
  return static_cast<std::size_t>(length);
}

PipelineStats runFilePipeline(const std::string& input_path, ChunkMode mode,
                              uint64_t seed, AccountSink* external_sink,
                              const std::string& jsonl_path,
                              std::vector<PendingView>* final_pending,
                              bool measure_feed_time) {
  std::unique_ptr<JsonlAccountSink> file_sink;
  AccountSink* sink = external_sink;
  if (!jsonl_path.empty()) {
    file_sink = std::make_unique<JsonlAccountSink>(jsonl_path);
    sink = file_sink.get();
  }
  if (sink == nullptr) {
    static CountingSink null_sink;
    sink = &null_sink;
  }

  ChunkScheduler scheduler = ChunkScheduler::forPath(input_path, mode, seed);
  std::ifstream input(input_path, std::ios::binary);
  if (!input) throw std::runtime_error("cannot open input: " + input_path);

  StreamingAttributor kernel(*sink);
  PipelineStats stats;

  std::string chunk;
  uint64_t position = 0;
  auto wall_start = std::chrono::steady_clock::now();
  while (position < scheduler.totalBytes()) {
    std::size_t length = scheduler.nextLength(position, &input);
    if (length == 0) break;
    chunk.resize(length);
    input.read(chunk.data(), static_cast<std::streamsize>(length));
    if (!input) {
      if (input.gcount() != static_cast<std::streamsize>(length)) {
        throw std::runtime_error("short read while streaming " + input_path);
      }
    }
    auto feed_start = std::chrono::steady_clock::now();
    kernel.feed(chunk.data(), length);
    auto feed_end = std::chrono::steady_clock::now();
    if (measure_feed_time) {
      stats.feed_ns += static_cast<uint64_t>(
          std::chrono::duration_cast<std::chrono::nanoseconds>(feed_end - feed_start).count());
    }
    stats.chunks++;
    position += length;
    stats.input_bytes = position;
    if (kernel.hasError()) {
      throw std::runtime_error("kernel error: " + kernel.error());
    }
  }
  kernel.finish();
  auto wall_end = std::chrono::steady_clock::now();
  stats.wall_ns = static_cast<uint64_t>(
      std::chrono::duration_cast<std::chrono::nanoseconds>(wall_end - wall_start).count());
  stats.records = kernel.recordsEmitted();
  if (final_pending != nullptr) kernel.collectPending(*final_pending);
  stats.pending_final = kernel.pendingObjectCount();
  stats.peak_rss_kb = peakRssKb();
  if (file_sink) file_sink->close();
  return stats;
}

}  // namespace ocean
