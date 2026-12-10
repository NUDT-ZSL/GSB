#include "chessstream/scheduler.hpp"

#include <algorithm>
#include <set>

namespace chessstream {

const char* toString(FeedMode mode) {
  switch (mode) {
    case FeedMode::Whole: return "whole";
    case FeedMode::ByteAtATime: return "byte_at_a_time";
    case FeedMode::MarkerSplit: return "marker_split";
    case FeedMode::Utf8Split: return "utf8_split";
    case FeedMode::EscapeSplit: return "escape_split";
    case FeedMode::Boundary: return "boundary";
    case FeedMode::Burst: return "burst";
    case FeedMode::SmallBlocks: return "small_blocks";
    case FeedMode::Batch64: return "batch64";
    case FeedMode::Mixed: return "mixed";
  }
  return "unknown";
}

bool parseFeedMode(const std::string& name, FeedMode& mode) {
  for (int i = 0; i <= static_cast<int>(FeedMode::Mixed); ++i) {
    FeedMode candidate = static_cast<FeedMode>(i);
    if (name == toString(candidate)) {
      mode = candidate;
      return true;
    }
  }
  return false;
}

ChunkScheduler::ChunkScheduler(const std::string& bytes, FeedMode mode,
                               std::uint64_t seed)
    : bytes_(bytes),
      mode_(mode),
      rngState_(seed != 0 ? seed : 1ULL) {
  buildCuts();
}

std::uint64_t ChunkScheduler::nextRng() {
  rngState_ ^= rngState_ << 13;
  rngState_ ^= rngState_ >> 7;
  rngState_ ^= rngState_ << 17;
  return rngState_;
}

std::uint64_t ChunkScheduler::randomStep(std::uint64_t low,
                                        std::uint64_t high) {
  const std::uint64_t value = nextRng();
  const std::uint64_t span = high - low + 1;
  return low + (value % span);
}

void ChunkScheduler::buildCuts() {
  const std::size_t n = bytes_.size();
  if (n == 0) return;

  switch (mode_) {
    case FeedMode::Whole:
      cuts_.push_back(n);
      break;
    case FeedMode::Boundary:
      for (std::size_t i = 0; i < n; ++i) {
        if (bytes_[i] == '\n') cuts_.push_back(i + 1);
      }
      if (cuts_.empty() || cuts_.back() != n) cuts_.push_back(n);
      break;
    case FeedMode::MarkerSplit: {
      static const char* const markers[] = {"BR|", "N|", "E|",
                                            "GSBSTREAM|"};
      std::set<std::size_t> unique;
      for (const char* marker : markers) {
        std::string needle = marker;
        std::size_t pos = 0;
        while ((pos = bytes_.find(needle, pos)) != std::string::npos) {
          for (std::size_t k = 1; k < needle.size(); ++k) {
            unique.insert(pos + k);
          }
          pos += needle.size();
        }
      }
      cuts_.assign(unique.begin(), unique.end());
      cuts_.push_back(n);
      break;
    }
    case FeedMode::Utf8Split: {
      for (std::size_t i = 0; i < n; ++i) {
        unsigned char b = static_cast<unsigned char>(bytes_[i]);
        int extra = 0;
        if (b >= 0xF0) extra = 3;
        else if (b >= 0xE0) extra = 2;
        else if (b >= 0xC0) extra = 1;
        else continue;
        for (int k = 1; k <= extra; ++k) {
          if (i + static_cast<std::size_t>(k) < n) {
            cuts_.push_back(i + static_cast<std::size_t>(k));
          }
        }
      }
      cuts_.push_back(n);
      break;
    }
    case FeedMode::EscapeSplit: {
      for (std::size_t i = 0; i + 1 < n; ++i) {
        if (bytes_[i] == '\\') cuts_.push_back(i + 1);
      }
      cuts_.push_back(n);
      break;
    }
    case FeedMode::ByteAtATime:
    case FeedMode::Burst:
    case FeedMode::SmallBlocks:
    case FeedMode::Batch64:
    case FeedMode::Mixed:
      break;  // generated lazily in next()
  }

  std::sort(cuts_.begin(), cuts_.end());
  cuts_.erase(std::unique(cuts_.begin(), cuts_.end()), cuts_.end());
}

bool ChunkScheduler::next(ChunkRange& chunk) {
  const std::size_t n = bytes_.size();
  if (cursor_ >= n && cutIndex_ >= cuts_.size()) return false;

  std::size_t begin = 0;
  std::size_t end = 0;

  switch (mode_) {
    case FeedMode::ByteAtATime:
      if (cursor_ >= n) return false;
      begin = cursor_;
      end = cursor_ + 1;
      cursor_ = end;
      break;
    case FeedMode::Burst: {
      if (cursor_ >= n) return false;
      std::size_t step = static_cast<std::size_t>(
          randomStep(256 * 1024, 2 * 1024 * 1024));
      begin = cursor_;
      end = std::min(n, cursor_ + step);
      cursor_ = end;
      break;
    }
    case FeedMode::SmallBlocks: {
      if (cursor_ >= n) return false;
      std::size_t step =
          static_cast<std::size_t>(randomStep(128, 2048));
      begin = cursor_;
      end = std::min(n, cursor_ + step);
      cursor_ = end;
      break;
    }
    case FeedMode::Batch64: {
      if (cursor_ >= n) return false;
      begin = cursor_;
      end = std::min(n, cursor_ + 64 * 1024);
      cursor_ = end;
      break;
    }
    case FeedMode::Mixed: {
      if (cursor_ >= n) return false;
      begin = cursor_;
      std::size_t step;
      if ((nextRng() & 1U) != 0) {
        step = 1;
      } else {
        step = static_cast<std::size_t>(
            randomStep(4 * 1024, 128 * 1024));
      }
      end = std::min(n, cursor_ + step);
      cursor_ = end;
      break;
    }
    default: {
      if (cutIndex_ >= cuts_.size()) return false;
      end = cuts_[cutIndex_++];
      begin = previousCut_;
      previousCut_ = end;
      if (begin >= end) return next(chunk);  // skip empty ranges
      break;
    }
  }

  chunk.begin = begin;
  chunk.end = end;
  ++chunksEmitted_;
  return true;
}

}  // namespace chessstream
