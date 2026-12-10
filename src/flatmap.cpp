#include "egk/egk.hpp"

#include <algorithm>
#include <cstdint>

namespace egk {

namespace {
constexpr uint64_t kEmpty = 0;
constexpr uint64_t kTomb = 1;

uint64_t mixHash(uint64_t h) noexcept {
  h ^= h >> 33;
  h *= 0xff51afd7ed558ccdULL;
  h ^= h >> 33;
  h *= 0xc4ceb9fe1a85ec53ULL;
  h ^= h >> 33;
  return h | 2ULL;
}
}  // namespace

// ---------------------------------------------------------------- NodeMap

void NodeMap::reserve(size_t expected) {
  size_t cap = 8;
  while (cap < expected * 2) cap <<= 1;
  hashes_.assign(cap, kEmpty);
  indices_.assign(cap, 0);
  mask_ = cap - 1;
  size_ = 0;
}

void NodeMap::clear() {
  std::fill(hashes_.begin(), hashes_.end(), kEmpty);
  size_ = 0;
}

uint32_t NodeMap::upsert(std::string_view id, uint32_t index,
                         const std::vector<Position>& pool, bool* inserted) {
  auto grow = [&](size_t expected) {
    size_t cap = 8;
    while (cap < expected * 2) cap <<= 1;
    std::vector<uint64_t> oldHash = std::move(hashes_);
    std::vector<uint32_t> oldIdx = std::move(indices_);
    hashes_.assign(cap, kEmpty);
    indices_.assign(cap, 0);
    mask_ = cap - 1;
    size_ = 0;
    for (size_t i = 0; i < oldHash.size(); ++i) {
      uint64_t h = oldHash[i];
      if (h == kEmpty || h == kTomb) continue;
      size_t slot = static_cast<size_t>(h) & mask_;
      while (hashes_[slot] != kEmpty) slot = (slot + 1) & mask_;
      hashes_[slot] = h;
      indices_[slot] = oldIdx[i];
      ++size_;
    }
  };
  if (hashes_.empty() || (size_ + 1) * 2 > hashes_.size())
    grow(hashes_.empty() ? 8 : (size_ + 1) * 2);
  const uint64_t h = mixHash(fnv1a(id));
  size_t slot = static_cast<size_t>(h) & mask_;
  size_t firstTomb = SIZE_MAX;
  while (true) {
    uint64_t cur = hashes_[slot];
    if (cur == kEmpty) {
      size_t target = firstTomb == SIZE_MAX ? slot : firstTomb;
      hashes_[target] = h;
      indices_[target] = index;
      ++size_;
      if (inserted) *inserted = true;
      return index;
    }
    if (cur == kTomb) {
      if (firstTomb == SIZE_MAX) firstTomb = slot;
    } else if (cur == h && pool[indices_[slot]].id == id) {
      if (inserted) *inserted = false;
      return indices_[slot];
    }
    slot = (slot + 1) & mask_;
  }
}

uint32_t NodeMap::find(std::string_view id,
                       const std::vector<Position>& pool) const {
  if (hashes_.empty()) return UINT32_MAX;
  const uint64_t h = mixHash(fnv1a(id));
  size_t slot = static_cast<size_t>(h) & mask_;
  while (true) {
    uint64_t cur = hashes_[slot];
    if (cur == kEmpty) return UINT32_MAX;
    if (cur != kTomb && cur == h && pool[indices_[slot]].id == id)
      return indices_[slot];
    slot = (slot + 1) & mask_;
  }
}

// --------------------------------------------------------------- StringMap

void StringMap::reserve(size_t expected) {
  size_t cap = 8;
  while (cap < expected * 2) cap <<= 1;
  hashes_.assign(cap, kEmpty);
  entries_.clear();
  mask_ = cap - 1;
  size_ = 0;
}

void StringMap::clear() {
  std::fill(hashes_.begin(), hashes_.end(), kEmpty);
  entries_.clear();
  size_ = 0;
}

bool StringMap::upsert(std::string_view key, uint32_t value) {
  auto grow = [&](size_t expected) {
    size_t cap = 8;
    while (cap < expected * 2) cap <<= 1;
    std::vector<uint64_t> rehashed(cap, kEmpty);
    size_t newMask = cap - 1;
    for (uint64_t cur : hashes_) {
      if (cur == kEmpty || cur == kTomb) continue;
      const Entry& e = entries_[static_cast<uint32_t>(cur - 1)];
      size_t slot = static_cast<size_t>(mixHash(fnv1a(e.key))) & newMask;
      while (rehashed[slot] != kEmpty) slot = (slot + 1) & newMask;
      rehashed[slot] = cur;
    }
    hashes_ = std::move(rehashed);
    mask_ = newMask;
  };
  if (hashes_.empty() || (size_ + 1) * 2 > hashes_.size())
    grow(hashes_.empty() ? 8 : (size_ + 1) * 2);
  const uint64_t h = mixHash(fnv1a(key));
  size_t slot = static_cast<size_t>(h) & mask_;
  while (true) {
    uint64_t cur = hashes_[slot];
    if (cur == kEmpty) {
      entries_.push_back(Entry{std::string(key), value});
      hashes_[slot] = static_cast<uint64_t>(entries_.size()) + 1;
      ++size_;
      return true;
    }
    uint32_t ei = static_cast<uint32_t>(cur - 1);
    if (entries_[ei].key == key) return false;
    slot = (slot + 1) & mask_;
  }
}

uint32_t StringMap::find(std::string_view key) const {
  if (hashes_.empty()) return UINT32_MAX;
  const uint64_t h = mixHash(fnv1a(key));
  size_t slot = static_cast<size_t>(h) & mask_;
  while (true) {
    uint64_t cur = hashes_[slot];
    if (cur == kEmpty) return UINT32_MAX;
    if (cur != kTomb) {
      uint32_t ei = static_cast<uint32_t>(cur - 1);
      if (entries_[ei].key == key) return entries_[ei].value;
    }
    slot = (slot + 1) & mask_;
  }
}

}  // namespace egk
