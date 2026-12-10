#pragma once

#include <cstdint>
#include <list>
#include <string>
#include <unordered_map>

namespace egk {

// 有界 LRU：按结果行字节预算淘汰，保证峰值不随题目数线性增长。
class ResultLru {
 public:
  explicit ResultLru(uint64_t byteBudget) : budget_(byteBudget) {}

  // 命中时把条目提到队首并通过 out 返回内容；未命中返回 false。
  bool get(const std::string& key, std::string& out) {
    auto it = index_.find(key);
    if (it == index_.end()) return false;
    entries_.splice(entries_.begin(), entries_, it->second);
    out = it->second->payload;
    return true;
  }

  void put(const std::string& key, std::string payload) {
    if (budget_ == 0) return;
    auto it = index_.find(key);
    if (it != index_.end()) {
      used_ -= it->second->payload.size();
      it->second->payload = std::move(payload);
      used_ += it->second->payload.size();
      entries_.splice(entries_.begin(), entries_, it->second);
    } else {
      Entry e{key, std::move(payload)};
      used_ += e.payload.size();
      entries_.push_front(std::move(e));
      index_[key] = entries_.begin();
    }
    evict();
  }

  uint64_t usedBytes() const noexcept { return used_; }
  uint64_t hits() const noexcept { return hits_; }
  uint64_t misses() const noexcept { return misses_; }
  void noteHit() noexcept { ++hits_; }
  void noteMiss() noexcept { ++misses_; }

 private:
  struct Entry {
    std::string key;
    std::string payload;
  };

  void evict() {
    while (used_ > budget_ && !entries_.empty()) {
      auto& back = entries_.back();
      used_ -= back.payload.size();
      index_.erase(back.key);
      entries_.pop_back();
    }
  }

  uint64_t budget_;
  uint64_t used_ = 0;
  uint64_t hits_ = 0;
  uint64_t misses_ = 0;
  std::list<Entry> entries_;
  std::unordered_map<std::string, std::list<Entry>::iterator> index_;
};

}  // namespace egk
