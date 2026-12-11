#pragma once

#include <cstddef>
#include <cstdint>
#include <functional>
#include <memory>
#include <string>
#include <string_view>
#include <unordered_map>
#include <vector>

#include "cnnet/model.hpp"

namespace cnnet {

enum class ArrivalMode {
  Whole,
  Byte,
  Name,
  Utf8,
  Attribute,
  Entity,
  Burst,
  Fixed
};

struct ParserOptions {
  bool keep_partial_elements = true;
  bool track_pending = true;
  bool emit_pending_trace = false;
  std::size_t pending_trace_limit = 200000;
  std::size_t fixed_chunk_size = 4096;
};

ArrivalMode parse_arrival_mode(std::string_view name);
const char* arrival_mode_name(ArrivalMode mode);
std::uint64_t process_peak_rss_kib();

class StreamIngestor {
 public:
  using OutcomeSink = std::function<void(DocumentOutcome&&)>;
  using PendingSink = std::function<void(const PendingSnapshot&)>;

  explicit StreamIngestor(ParserOptions options = {});
  ~StreamIngestor();

  StreamIngestor(const StreamIngestor&) = delete;
  StreamIngestor& operator=(const StreamIngestor&) = delete;

  void set_outcome_sink(OutcomeSink sink);
  void set_pending_sink(PendingSink sink);
  void feed(const char* data, std::size_t length);
  void finish();

  const IngestSummary& summary() const { return summary_; }
  const PendingSummary& pending_summary() const { return pending_; }

 private:
  struct Impl;
  std::unique_ptr<Impl> impl_;
  IngestSummary summary_;
  PendingSummary pending_;
};

struct FileRunResult {
  IngestSummary summary;
  PendingSummary pending;
};

FileRunResult run_file(const std::string& path, ArrivalMode mode,
                       ParserOptions options,
                       StreamIngestor::OutcomeSink outcome_sink,
                       StreamIngestor::PendingSink pending_sink = {});

}  // namespace cnnet
