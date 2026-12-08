#include "gsb/baseline_kernel.hpp"

#include <map>
#include <stdexcept>

namespace gsb {

void BaselineFrameKernel::LoadBlock(std::vector<uint8_t> block) {
  stream_ = std::move(block);
  uint64_t count = 0;
  size_t pos = 0;
  while (stream_.size() - pos >= fmt::kHeaderLen) {
    fmt::FrameLayout layout;
    if (!fmt::ParseHeader(stream_.data() + pos, stream_.size() - pos, layout)) {
      throw std::runtime_error("BaselineFrameKernel::LoadBlock: bad header at " +
                               std::to_string(pos));
    }
    if (stream_.size() - pos < layout.total_len) {
      throw std::runtime_error("BaselineFrameKernel::LoadBlock: truncated frame");
    }
    ++count;
    pos += layout.total_len;
  }
  frame_count_ = count;
}

std::vector<BaselineFrameKernel::ParsedFrame> BaselineFrameKernel::ParseAll() const {
  std::vector<ParsedFrame> frames;
  frames.reserve(static_cast<size_t>(frame_count_));
  size_t pos = 0;
  while (stream_.size() - pos >= fmt::kHeaderLen) {
    const uint8_t* here = stream_.data() + pos;
    fmt::FrameLayout layout;
    // The initial implementation trusts the stream and parses every field into
    // owning std::string objects on every call.
    if (!fmt::ParseHeader(here, stream_.size() - pos, layout)) break;
    if (stream_.size() - pos < layout.total_len) break;

    ParsedFrame frame;
    frame.seq = layout.seq;
    frame.offset = static_cast<uint32_t>(pos);
    frame.frame_len = layout.total_len;
    frame.timestamp_ns = layout.timestamp_ns;
    frame.weight_g = layout.weight_g;
    frame.category.assign(reinterpret_cast<const char*>(layout.Category(here).data()),
                          layout.category_len);
    frame.batch.assign(reinterpret_cast<const char*>(layout.Batch(here).data()),
                       layout.batch_len);
    frame.spectrum.assign(reinterpret_cast<const char*>(layout.Spectrum(here).data()),
                          layout.spectrum_len);
    frame.note.assign(reinterpret_cast<const char*>(layout.Note(here).data()),
                      layout.note_len);
    frames.push_back(std::move(frame));
    pos += layout.total_len;
  }
  return frames;
}

std::vector<AttributionRecord> BaselineFrameKernel::Query(std::string_view category,
                                                          std::string_view batch) const {
  const std::vector<ParsedFrame> frames = ParseAll();
  std::vector<AttributionRecord> result;
  for (const ParsedFrame& frame : frames) {
    if (frame.category != category || frame.batch != batch) continue;
    AttributionRecord record;
    record.seq = frame.seq;
    record.offset = frame.offset;
    record.frame_len = frame.frame_len;
    record.category = frame.category;
    record.batch = frame.batch;
    record.spectrum = frame.spectrum;
    record.note = frame.note;
    record.timestamp_ns = frame.timestamp_ns;
    record.weight_g = frame.weight_g;
    result.push_back(std::move(record));
  }
  return result;
}

std::vector<CategorySummary> BaselineFrameKernel::CategorySummaries() const {
  const std::vector<ParsedFrame> frames = ParseAll();
  std::map<std::string, CategorySummary> agg;
  for (const ParsedFrame& frame : frames) {
    CategorySummary& summary = agg[frame.category];
    summary.category = frame.category;
    summary.frame_count += 1;
    summary.weight_g_sum += frame.weight_g;
  }
  std::vector<CategorySummary> result;
  result.reserve(agg.size());
  for (auto& [category, summary] : agg) result.push_back(std::move(summary));
  return result;
}

std::vector<AttributionRecord> LegacyProcessFixedChunks(const std::vector<uint8_t>& stream,
                                                       size_t chunk_bytes,
                                                       LegacyChunkStats* stats) {
  LegacyChunkStats local;
  if (stats == nullptr) stats = &local;
  stats->chunks = 0;
  stats->frames_emitted = 0;
  stats->truncated_records = 0;
  stats->dropped_trailing_headers = 0;

  std::vector<AttributionRecord> records;
  if (chunk_bytes == 0) chunk_bytes = 4096;

  for (size_t base = 0; base < stream.size(); base += chunk_bytes) {
    ++stats->chunks;
    const size_t clen = std::min(chunk_bytes, stream.size() - base);
    const uint8_t* chunk = stream.data() + base;
    size_t pos = 0;
    while (pos < clen) {
      if (clen - pos < fmt::kHeaderLen) {
        ++stats->dropped_trailing_headers;
        break;
      }
      fmt::FrameLayout layout;
      if (!fmt::ParseHeader(chunk + pos, clen - pos, layout)) {
        const size_t rel = fmt::FindMagic(chunk + pos + 1, clen - pos - 1);
        if (rel == size_t(-1)) break;
        pos += 1 + rel;
        continue;
      }

      const size_t available = clen - pos;
      const bool truncated = available < layout.total_len;

      // Clamp each variable field to the payload bytes actually present in
      // this chunk. This is the historical truncation / cross-field misread.
      size_t payload_avail = available - fmt::kHeaderLen;
      uint16_t cat_len = std::min<uint16_t>(layout.category_len,
                                            static_cast<uint16_t>(payload_avail));
      payload_avail -= cat_len;
      uint16_t batch_len = std::min<uint16_t>(layout.batch_len,
                                             static_cast<uint16_t>(payload_avail));
      payload_avail -= batch_len;
      uint16_t spec_len = std::min<uint16_t>(layout.spectrum_len,
                                            static_cast<uint16_t>(payload_avail));
      payload_avail -= spec_len;
      uint16_t note_len = std::min<uint16_t>(layout.note_len,
                                             static_cast<uint16_t>(payload_avail));

      AttributionRecord record;
      record.seq = layout.seq;
      record.offset = static_cast<uint32_t>(base + pos);
      record.frame_len = layout.total_len;
      record.timestamp_ns = layout.timestamp_ns;
      record.weight_g = layout.weight_g;
      const uint8_t* payload = chunk + pos + fmt::kHeaderLen;
      record.category.assign(reinterpret_cast<const char*>(payload), cat_len);
      payload += cat_len;
      record.batch.assign(reinterpret_cast<const char*>(payload), batch_len);
      payload += batch_len;
      record.spectrum.assign(reinterpret_cast<const char*>(payload), spec_len);
      payload += spec_len;
      record.note.assign(reinterpret_cast<const char*>(payload), note_len);
      records.push_back(std::move(record));
      ++stats->frames_emitted;
      if (truncated) {
        ++stats->truncated_records;
        break;  // rest of the chunk belongs to the truncated frame tail
      }
      pos += layout.total_len;
    }
  }
  return records;
}

}  // namespace gsb
