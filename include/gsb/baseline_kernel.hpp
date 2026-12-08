// Initial implementation (the performance/correctness anchor for the task).
//
// BaselineFrameKernel is a deliberately simple first version: the raw stream is
// stored whole and EVERY query/summary call re-parses the entire byte stream
// from offset zero, copying every field into std::string objects. It is fully
// correct on a complete block but scales as O(frames * queries) and allocates
// heavily, which is the "same query gets slower as batches accumulate"
// behaviour described in the task. It is used only as the comparison baseline
// for the benchmark gates.
//
// LegacyChunkProcessor reproduces the pre-kernel chunking defect: fixed-size
// chunks are parsed independently with no cross-chunk carry. Frames straddling
// a chunk edge are emitted with clamped/truncated fields and the next chunk
// starts mid-frame, producing exactly the mis-attribution and truncated-note
// symptoms from the field. It exists for defect reproduction/regression
// evidence and is never used by the measured kernel path.
#pragma once

#include <cstddef>
#include <cstdint>
#include <string>
#include <string_view>
#include <vector>

#include "gsb/attribution.hpp"
#include "gsb/frame_kernel.hpp"

namespace gsb {

class BaselineFrameKernel final : public IQueryKernel {
 public:
  void LoadBlock(std::vector<uint8_t> block);

  uint64_t frame_count() const override { return frame_count_; }

  std::vector<AttributionRecord> Query(std::string_view category,
                                      std::string_view batch) const override;
  std::vector<CategorySummary> CategorySummaries() const override;

 private:
  struct ParsedFrame {
    uint32_t seq = 0;
    uint32_t offset = 0;
    uint32_t frame_len = 0;
    std::string category;
    std::string batch;
    std::string spectrum;
    std::string note;
    uint64_t timestamp_ns = 0;
    int64_t weight_g = 0;
  };

  // Re-parses the whole stream. This is the initial implementation's core
  // cost: invoked on every query and every summary call.
  std::vector<ParsedFrame> ParseAll() const;

  std::vector<uint8_t> stream_;
  uint64_t frame_count_ = 0;
};

struct LegacyChunkStats {
  uint64_t chunks = 0;
  uint64_t frames_emitted = 0;
  uint64_t truncated_records = 0;  // emitted with fields clamped at a chunk edge
  uint64_t dropped_trailing_headers = 0;
};

// Parses each fixed-size chunk independently (no carry). Returns all records
// the legacy path could attribute (seq is taken from the in-chunk header).
std::vector<AttributionRecord> LegacyProcessFixedChunks(const std::vector<uint8_t>& stream,
                                                       size_t chunk_bytes,
                                                       LegacyChunkStats* stats = nullptr);

}  // namespace gsb
