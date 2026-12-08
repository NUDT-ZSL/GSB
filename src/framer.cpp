#include "gsb/framer.hpp"

#include <algorithm>
#include <cstring>
#include <stdexcept>

namespace gsb {

FrameFramer::FrameFramer(uint32_t max_frame) : max_frame_(max_frame) {
  buffer_.reserve(1 << 16);
}

void FrameFramer::Compact(size_t consumed) {
  if (consumed == 0) return;
  if (consumed >= buffer_.size()) {
    buffer_.clear();
    return;
  }
  std::memmove(buffer_.data(), buffer_.data() + consumed, buffer_.size() - consumed);
  buffer_.resize(buffer_.size() - consumed);
}

void FrameFramer::Feed(const uint8_t* data, size_t n, const FrameCallback& on_frame) {
  if (finished_) throw std::runtime_error("FrameFramer::Feed after Finish");
  if (n != 0) buffer_.insert(buffer_.end(), data, data + n);
  Process(on_frame);
}

void FrameFramer::Process(const FrameCallback& on_frame) {
  size_t pos = 0;
  while (buffer_.size() - pos >= fmt::kHeaderLen) {
    const uint8_t* here = buffer_.data() + pos;
    const size_t avail = buffer_.size() - pos;

    fmt::FrameLayout layout;
    if (!fmt::ParseHeader(here, avail, layout)) {
      // Not at a frame boundary (chunk split inside a previous field or a
      // corrupted marker). Resync to the next magic marker.
      const size_t rel = fmt::FindMagic(here + 1, avail - 1);
      if (rel == size_t(-1)) {
        // Keep the last up-to-3 bytes: they may be a partial magic marker
        // ("G", "GS", "GSF") completed by the next chunk.
        pos = buffer_.size() - std::min<size_t>(3, buffer_.size());
        break;
      }
      pos += 1 + rel;
      continue;
    }

    if (layout.total_len > max_frame_) {
      // Implausible length: skip this header and resync.
      const size_t rel = fmt::FindMagic(here + 1, avail - 1);
      if (rel == size_t(-1)) {
        pos = buffer_.size() - std::min<size_t>(3, buffer_.size());
        break;
      }
      pos += 1 + rel;
      continue;
    }

    if (avail < layout.total_len) {
      // Whole frame has not arrived yet; wait for the next chunk.
      break;
    }

    FrameView view;
    view.data = here;
    view.length = layout.total_len;
    view.layout = layout;
    on_frame(view);
    ++frame_count_;
    pos += layout.total_len;
  }
  Compact(pos);
}

void FrameFramer::Finish() {
  finished_ = true;
  if (!buffer_.empty()) {
    throw std::runtime_error(
        "FrameFramer::Finish: " + std::to_string(buffer_.size()) +
        " trailing byte(s) without a complete frame");
  }
}

}  // namespace gsb
