#include "gsb/frame_kernel.hpp"

#include <algorithm>
#include <fstream>
#include <stdexcept>

namespace gsb {

FastFrameKernel::FastFrameKernel() {
  combo_index_.reserve(256);
  categories_.reserve(64);
  posting_offsets_.reserve(256);
}

size_t FastFrameKernel::posting_bytes() const {
  size_t total = posting_offsets_.capacity() * sizeof(std::vector<uint32_t>);
  for (const auto& posting : posting_offsets_)
    total += posting.capacity() * sizeof(uint32_t);
  return total;
}

void FastFrameKernel::IndexFrame(const uint8_t* frame, const fmt::FrameLayout& layout,
                                 uint32_t offset) {
  FrameMeta meta{};
  meta.offset = offset;
  meta.total_len = layout.total_len;
  meta.seq = layout.seq;
  meta.timestamp_ns = layout.timestamp_ns;
  meta.weight_g = layout.weight_g;
  meta.category_len = layout.category_len;
  meta.batch_len = layout.batch_len;
  meta.spectrum_len = layout.spectrum_len;
  meta.note_len = layout.note_len;

  const std::string_view category = layout.Category(frame);
  const std::string_view batch = layout.Batch(frame);

  ComboKey key{std::string(category), std::string(batch)};
  auto it = combo_index_.find(key);
  uint32_t combo_id;
  if (it == combo_index_.end()) {
    combo_id = static_cast<uint32_t>(combos_.size());
    combo_index_.emplace(key, combo_id);
    combos_.push_back(std::move(key));
    posting_offsets_.emplace_back();
    posting_offsets_.back().reserve(64);
  } else {
    combo_id = it->second;
  }
  meta.combo_id = combo_id;

  frames_.push_back(meta);
  posting_offsets_[combo_id].push_back(offset);

  CategoryAgg& agg = categories_[std::string(category)];
  agg.count += 1;
  agg.weight_g_sum += layout.weight_g;
}

void FastFrameKernel::ParseBlock() {
  size_t pos = 0;
  while (store_.size() - pos >= fmt::kHeaderLen) {
    const uint8_t* here = store_.data() + pos;
    fmt::FrameLayout layout;
    if (!fmt::ParseHeader(here, store_.size() - pos, layout)) {
      throw std::runtime_error(
          "FastFrameKernel::LoadBlock: invalid frame header at offset " +
          std::to_string(pos));
    }
    if (store_.size() - pos < layout.total_len) {
      throw std::runtime_error(
          "FastFrameKernel::LoadBlock: truncated frame at offset " + std::to_string(pos));
    }
    IndexFrame(here, layout, static_cast<uint32_t>(pos));
    pos += layout.total_len;
  }
  if (pos != store_.size()) {
    throw std::runtime_error("FastFrameKernel::LoadBlock: trailing bytes");
  }
}

void FastFrameKernel::LoadBlock(std::vector<uint8_t> block) {
  if (block_loaded_) throw std::runtime_error("FastFrameKernel already loaded");
  store_ = std::move(block);
  block_loaded_ = true;
  ParseBlock();
}

void FastFrameKernel::FeedChunk(const uint8_t* data, size_t n) {
  if (block_loaded_) throw std::runtime_error("FastFrameKernel cannot mix load modes");
  framer_.Feed(data, n, [this](const FrameFramer::FrameView& view) {
    const uint32_t offset = static_cast<uint32_t>(store_.size());
    store_.insert(store_.end(), view.data, view.data + view.length);
    IndexFrame(store_.data() + offset, view.layout, offset);
  });
}

void FastFrameKernel::FinishStream() {
  if (stream_finished_) return;
  framer_.Finish();
  stream_finished_ = true;
}

AttributionRecord FastFrameKernel::DecodeFrame(uint32_t offset) const {
  const uint8_t* frame = store_.data() + offset;
  fmt::FrameLayout layout;
  if (!fmt::ParseHeader(frame, store_.size() - offset, layout)) {
    throw std::runtime_error("FastFrameKernel::DecodeFrame: invalid frame at offset " +
                             std::to_string(offset));
  }
  AttributionRecord record;
  record.seq = layout.seq;
  record.offset = offset;
  record.frame_len = layout.total_len;
  record.timestamp_ns = layout.timestamp_ns;
  record.weight_g = layout.weight_g;
  record.category.assign(
      reinterpret_cast<const char*>(frame + fmt::kHeaderLen), layout.category_len);
  record.batch.assign(
      reinterpret_cast<const char*>(frame + fmt::kHeaderLen + layout.category_len),
      layout.batch_len);
  record.spectrum.assign(
      reinterpret_cast<const char*>(
          frame + fmt::kHeaderLen + layout.category_len + layout.batch_len),
      layout.spectrum_len);
  record.note.assign(
      reinterpret_cast<const char*>(
          frame + fmt::kHeaderLen + layout.category_len + layout.batch_len +
          layout.spectrum_len),
      layout.note_len);
  return record;
}

std::vector<AttributionRecord> FastFrameKernel::Query(std::string_view category,
                                                     std::string_view batch) const {
  ComboKey key{std::string(category), std::string(batch)};
  auto it = combo_index_.find(key);
  if (it == combo_index_.end()) return {};
  const std::vector<uint32_t>& offsets = posting_offsets_[it->second];
  std::vector<AttributionRecord> result;
  result.reserve(offsets.size());
  for (uint32_t offset : offsets) result.push_back(DecodeFrame(offset));
  return result;
}

std::vector<CategorySummary> FastFrameKernel::CategorySummaries() const {
  std::vector<CategorySummary> summary;
  summary.reserve(categories_.size());
  for (const auto& [category, agg] : categories_) {
    summary.push_back(CategorySummary{category, agg.count, agg.weight_g_sum});
  }
  std::sort(summary.begin(), summary.end(),
            [](const CategorySummary& a, const CategorySummary& b) {
              return a.category < b.category;
            });
  return summary;
}

uint64_t FastFrameKernel::SeqChecksum() const {
  CanonicalChecksum checksum;
  for (const FrameMeta& meta : frames_) {
    checksum.UpdateRecord(ToRecord(meta));
  }
  return checksum.value();
}

void FastFrameKernel::WriteQueryDump(
    const std::vector<std::pair<std::string, std::string>>& keys,
    const std::string& path) const {
  WriteKernelQueryDump(*this, keys, path);
}

std::vector<AttributionRecord> CollectQueryRecords(
    const IQueryKernel& kernel,
    const std::vector<std::pair<std::string, std::string>>& keys) {
  std::vector<AttributionRecord> all;
  uint64_t expected = kernel.frame_count();
  all.reserve(static_cast<size_t>(expected));
  for (const auto& [category, batch] : keys) {
    std::vector<AttributionRecord> part = kernel.Query(category, batch);
    all.insert(all.end(), std::make_move_iterator(part.begin()),
               std::make_move_iterator(part.end()));
  }
  return all;
}

void WriteKernelQueryDump(
    const IQueryKernel& kernel,
    const std::vector<std::pair<std::string, std::string>>& keys,
    const std::string& path) {
  std::vector<AttributionRecord> all = CollectQueryRecords(kernel, keys);
  WriteAttributionTsv(path, std::move(all));
}

}  // namespace gsb
