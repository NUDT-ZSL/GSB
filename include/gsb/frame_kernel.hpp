// Public integrable query kernel.
//
// FastFrameKernel builds a compact one-pass index over a GSF1 frame stream:
//   - raw frame bytes live in one append/owned byte store (offsets, no pointers
//     held across growth);
//   - per-frame fixed metadata in a contiguous vector (32-40 B/frame);
//   - a hash index from (category, batch) to posting lists of frame ids;
//   - per-category count/weight aggregates maintained during the single parse.
// Queries are O(posting size) with no re-parsing; the index is immutable after
// ingestion, so concurrent query()/categorySummary() calls are safe.
#pragma once

#include <cstdint>
#include <string>
#include <string_view>
#include <unordered_map>
#include <utility>
#include <vector>

#include "gsb/attribution.hpp"
#include "gsb/framer.hpp"

namespace gsb {

// Minimal query interface implemented by both the optimized kernel and the
// initial naive implementation so the benchmark driver exercises them
// identically.
class IQueryKernel {
 public:
  virtual ~IQueryKernel() = default;
  virtual uint64_t frame_count() const = 0;
  virtual std::vector<AttributionRecord> Query(std::string_view category,
                                              std::string_view batch) const = 0;
  virtual std::vector<CategorySummary> CategorySummaries() const = 0;
};

class FastFrameKernel final : public IQueryKernel {
 public:
  FastFrameKernel();

  // Block ingestion: takes ownership of the complete stream buffer (no copy).
  // Parses and indexes every frame in one pass.
  void LoadBlock(std::vector<uint8_t> block);

  // Streaming ingestion: feed arbitrary chunks (any split position). Complete
  // frames are copied into the internal store and indexed incrementally.
  void FeedChunk(const uint8_t* data, size_t n);
  void FinishStream();

  uint64_t frame_count() const override { return static_cast<uint64_t>(frames_.size()); }
  size_t stored_bytes() const { return store_.size(); }
  size_t metadata_bytes() const { return frames_.size() * sizeof(FrameMeta); }
  size_t posting_bytes() const;

  std::vector<AttributionRecord> Query(std::string_view category,
                                      std::string_view batch) const override;
  std::vector<CategorySummary> CategorySummaries() const override;

  // Runs the query API for every key, collects all attribution records and
  // writes them as a seq-ordered TSV (used by benchmark dumps and conformance).
  void WriteQueryDump(const std::vector<std::pair<std::string, std::string>>& keys,
                      const std::string& path) const;

  // Canonical checksum over all frames in storage (seq) order.
  uint64_t SeqChecksum() const;

 private:
  struct FrameMeta {
    uint32_t offset;       // offset of the full frame in store_
    uint32_t total_len;
    uint32_t seq;
    uint32_t combo_id;
    uint64_t timestamp_ns;
    int64_t weight_g;
    uint16_t category_len;
    uint16_t batch_len;
    uint16_t spectrum_len;
    uint16_t note_len;
  };

  struct ComboKey {
    std::string category;
    std::string batch;
    bool operator==(const ComboKey& other) const {
      return category == other.category && batch == other.batch;
    }
  };

  struct ComboHash {
    size_t operator()(const ComboKey& key) const {
      uint64_t h = 1469598103934665603ULL;
      auto mix = [&](const std::string& s) {
        for (unsigned char c : s) {
          h ^= c;
          h *= 1099511628211ULL;
        }
        h ^= static_cast<uint64_t>(s.size());
        h *= 1099511628211ULL;
      };
      mix(key.category);
      mix(key.batch);
      return static_cast<size_t>(h);
    }
  };

  struct CategoryAgg {
    uint64_t count = 0;
    int64_t weight_g_sum = 0;
  };

  void IndexFrame(const uint8_t* frame, const fmt::FrameLayout& layout, uint32_t offset);
  AttributionRecord DecodeFrame(uint32_t offset) const;
  AttributionRecord ToRecord(const FrameMeta& meta) const { return DecodeFrame(meta.offset); }
  void ParseBlock();

  std::vector<uint8_t> store_;
  std::vector<FrameMeta> frames_;
  std::vector<ComboKey> combos_;
  std::unordered_map<ComboKey, uint32_t, ComboHash> combo_index_;
  // Posting lists store frame byte offsets (not frame ids) so Query decodes
  // straight from the store with one random access per frame.
  std::vector<std::vector<uint32_t>> posting_offsets_;
  std::unordered_map<std::string, CategoryAgg> categories_;
  FrameFramer framer_;
  bool block_loaded_ = false;
  bool stream_finished_ = false;
};

// Shared helper: query every key through the kernel and write a seq-ordered TSV.
std::vector<AttributionRecord> CollectQueryRecords(
    const IQueryKernel& kernel,
    const std::vector<std::pair<std::string, std::string>>& keys);

void WriteKernelQueryDump(const IQueryKernel& kernel,
                         const std::vector<std::pair<std::string, std::string>>& keys,
                         const std::string& path);

}  // namespace gsb
