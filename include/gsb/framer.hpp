// Streaming frame reassembler: feeds arbitrary byte chunks and emits complete
// GSF1 frames. It carries partial frames across chunk boundaries and never
// truncates a variable field at a chunk edge.
#pragma once

#include <cstddef>
#include <cstdint>
#include <functional>
#include <vector>

#include "gsb/format.hpp"

namespace gsb {

class FrameFramer {
 public:
  struct FrameView {
    const uint8_t* data = nullptr;  // full frame bytes, valid only in callback
    size_t length = 0;
    fmt::FrameLayout layout;

    std::string_view Category() const { return layout.Category(data); }
    std::string_view Batch() const { return layout.Batch(data); }
    std::string_view Spectrum() const { return layout.Spectrum(data); }
    std::string_view Note() const { return layout.Note(data); }
  };

  using FrameCallback = std::function<void(const FrameView&)>;

  explicit FrameFramer(uint32_t max_frame = fmt::kMaxFrameLen);

  // Appends [data, data+n) and emits every complete frame currently available.
  // The callback's FrameView points into internal storage and must not be
  // retained beyond the callback (copy fields if needed).
  void Feed(const uint8_t* data, size_t n, const FrameCallback& on_frame);

  // Call after the final chunk. Throws if a partial frame / trailing bytes remain.
  void Finish();

  uint64_t frame_count() const { return frame_count_; }
  size_t buffered_bytes() const { return buffer_.size(); }

 private:
  void Process(const FrameCallback& on_frame);
  void Compact(size_t consumed);

  std::vector<uint8_t> buffer_;
  uint64_t frame_count_ = 0;
  uint32_t max_frame_;
  bool finished_ = false;
};

}  // namespace gsb
