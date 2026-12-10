#include "tvstep/parser.hpp"

#include <algorithm>
#include <array>
#include <cassert>
#include <chrono>
#include <cstring>
#include <limits>
#include <string_view>
#include <utility>

namespace tvstep {
namespace {

constexpr std::array<std::uint8_t, 4> kMagicBytes = {'T', 'V', 'R', '1'};
constexpr std::uint32_t kDigestSeedLow = 0U;
constexpr std::uint32_t kDigestSeedHigh = 0x9E3779B9U;
constexpr std::size_t kMaxLatencySamples = 1'000'000;

bool is_magic_at(const std::uint8_t* data) {
  return data[0] == kMagicBytes[0] && data[1] == kMagicBytes[1] &&
         data[2] == kMagicBytes[2] && data[3] == kMagicBytes[3];
}

std::uint64_t percentile_index(std::uint64_t count, std::uint64_t numerator,
                              std::uint64_t denominator) {
  if (count == 0) {
    return 0;
  }
  const std::uint64_t rank =
      (count * numerator + denominator - 1) / denominator;
  return rank == 0 ? 0 : rank - 1;
}

bool same_prefix(const std::uint8_t* data, std::size_t size,
                 const std::array<std::uint8_t, 4>& prefix) {
  if (size < prefix.size()) {
    return false;
  }
  return std::memcmp(data, prefix.data(), prefix.size()) == 0;
}

}  // namespace

const char* reject_category_name(RejectCategory category) {
  switch (category) {
    case RejectCategory::header_length_conflict:
      return "header_length_conflict";
    case RejectCategory::extension_block_error:
      return "extension_block_error";
    case RejectCategory::tail_truncated:
      return "tail_truncated";
  }
  return "unknown";
}

StreamParser::StreamParser(ParserOptions options) : options_(options) {
  if (options_.max_record_bytes < kHeaderSize + kCoreSize + kTrailerSize) {
    options_.max_record_bytes = kHeaderSize + kCoreSize + kTrailerSize;
  }
  summary_.accepted_digest = 0;
  summary_.rejected_digest = 0;
}

void StreamParser::reset_digest(std::uint64_t& digest, std::uint64_t seed) {
  digest = seed;
}

std::uint64_t StreamParser::initial_digest() {
  const std::uint64_t low = crc32_raw_begin() ^ kDigestSeedLow;
  const std::uint64_t high = crc32_raw_begin() ^ kDigestSeedHigh;
  return (high << 32U) | low;
}

void StreamParser::digest_bytes(std::uint64_t& digest, const void* data,
                                std::size_t size) {
  std::uint32_t low = static_cast<std::uint32_t>(digest & 0xFFFFFFFFULL);
  std::uint32_t high =
      static_cast<std::uint32_t>((digest >> 32U) & 0xFFFFFFFFULL);
  low = crc32_raw_update(low, data, size);
  high = crc32_raw_update(high, data, size);
  digest = (static_cast<std::uint64_t>(high) << 32U) |
           static_cast<std::uint64_t>(low);
}

void StreamParser::digest_u8(std::uint64_t& digest, std::uint8_t value) {
  digest_bytes(digest, &value, 1);
}

void StreamParser::digest_u32(std::uint64_t& digest, std::uint32_t value) {
  std::uint8_t bytes[4];
  write_u32(bytes, value);
  digest_bytes(digest, bytes, sizeof(bytes));
}

void StreamParser::digest_i32(std::uint64_t& digest, std::int32_t value) {
  digest_u32(digest, static_cast<std::uint32_t>(value));
}

void StreamParser::digest_u64(std::uint64_t& digest, std::uint64_t value) {
  std::uint8_t bytes[8];
  write_u64(bytes, value);
  digest_bytes(digest, bytes, sizeof(bytes));
}

std::uint64_t StreamParser::finish_digest(std::uint64_t digest) {
  const std::uint32_t low = crc32_raw_finalize(
      static_cast<std::uint32_t>(digest & 0xFFFFFFFFULL));
  const std::uint32_t high = crc32_raw_finalize(
      static_cast<std::uint32_t>((digest >> 32U) & 0xFFFFFFFFULL));
  std::uint64_t value = (static_cast<std::uint64_t>(high) << 32U) | low;
  value ^= value >> 32U;
  value *= 0xD6E8FEB86659FD93ULL;
  value ^= value >> 32U;
  return value;
}

std::uint64_t StreamParser::finish_aggregate(std::uint64_t digest) {
  digest ^= digest >> 32U;
  digest *= 0xD6E8FEB86659FD93ULL;
  digest ^= digest >> 32U;
  return digest;
}

std::uint64_t StreamParser::absolute_offset() const {
  return buffer_base_offset_ + static_cast<std::uint64_t>(cursor_);
}

void StreamParser::feed(const void* data, std::size_t size) {
  if (finished_) {
    return;
  }
  const auto start_time = std::chrono::steady_clock::now();
  current_feed_start_ = total_fed_;
  pending_chunk_has_record_ = false;

  if (size != 0) {
    const auto old_size = buffer_.size();
    buffer_.resize(old_size + size);
    std::memcpy(buffer_.data() + old_size, data, size);
    total_fed_ += static_cast<std::uint64_t>(size);
  }

  drain(false);

  const auto elapsed = std::chrono::duration_cast<std::chrono::nanoseconds>(
                           std::chrono::steady_clock::now() - start_time)
                           .count();
  if (size != 0) {
    const auto value = static_cast<std::uint64_t>(std::max<std::int64_t>(
        elapsed, 0));
    if (feed_latencies_.size() < kMaxLatencySamples) {
      feed_latencies_.push_back(value);
    }
    feed_latency_.count += 1;
    feed_latency_.max_ns = std::max(feed_latency_.max_ns, value);
    feed_latency_.total_ns += value;
  }
}

void StreamParser::finish() {
  if (finished_) {
    return;
  }
  drain(true);
  finished_ = true;

  if (!feed_latencies_.empty()) {
    std::sort(feed_latencies_.begin(), feed_latencies_.end());
    const std::uint64_t count =
        static_cast<std::uint64_t>(feed_latencies_.size());
    feed_latency_.p50_ns =
        feed_latencies_[percentile_index(count, 50, 100)];
    feed_latency_.p95_ns =
        feed_latencies_[percentile_index(count, 95, 100)];
  }

  summary_.batch_bytes = total_fed_;
  summary_.empty_batch = total_fed_ == 0 ? 1 : 0;
  summary_.padding_only =
      (total_fed_ != 0 && summary_.record_candidates == 0 &&
       summary_.filler_bytes == total_fed_)
          ? 1
          : 0;
  summary_.accepted_digest = finish_aggregate(summary_.accepted_digest);
  summary_.rejected_digest = finish_aggregate(summary_.rejected_digest);
}

void StreamParser::consume_bytes(std::size_t count) {
  cursor_ += count;
  compact_if_needed();
}

void StreamParser::compact_if_needed() {
  if (cursor_ < options_.compact_threshold_bytes) {
    return;
  }
  if (cursor_ <= buffer_.size() / 2U) {
    return;
  }
  const std::size_t removed = cursor_;
  buffer_.erase(buffer_.begin(), buffer_.begin() + static_cast<std::ptrdiff_t>(removed));
  buffer_base_offset_ += static_cast<std::uint64_t>(removed);
  cursor_ = 0;
}

bool StreamParser::find_magic(std::size_t& relative_index) const {
  if (cursor_ >= buffer_.size()) {
    return false;
  }
  const std::uint8_t* begin = buffer_.data();
  for (std::size_t i = cursor_; i + 4 <= buffer_.size(); ++i) {
    if (begin[i] == kMagicBytes[0] && begin[i + 1] == kMagicBytes[1] &&
        begin[i + 2] == kMagicBytes[2] && begin[i + 3] == kMagicBytes[3]) {
      relative_index = i;
      return true;
    }
  }
  return false;
}

void StreamParser::discard_prefix(std::size_t count, ScanMode mode) {
  if (count == 0) {
    return;
  }
  if (mode == ScanMode::normal) {
    summary_.filler_bytes += static_cast<std::uint64_t>(count);
  }
  cursor_ += count;
  compact_if_needed();
}

bool StreamParser::decode_header(Header& header) const {
  if (cursor_ + kHeaderSize > buffer_.size()) {
    return false;
  }
  const std::uint8_t* bytes = buffer_.data() + cursor_;
  if (!is_magic_at(bytes)) {
    return false;
  }
  if (read_u16(bytes + 4) != kProtocolVersion ||
      read_u16(bytes + 6) != kHeaderSize) {
    return false;
  }
  const std::uint32_t header_crc = read_u32(bytes + 48);
  if (crc32_ieee(bytes, 48) != header_crc) {
    return false;
  }

  header.record_length = read_u32(bytes + 8);
  header.flags = read_u32(bytes + 12);
  header.device_length = read_u16(bytes + 16);
  header.extension_count = read_u16(bytes + 18);
  header.step_no = read_u32(bytes + 20);
  header.payload_crc32 = read_u32(bytes + 24);
  header.extension_length = read_u32(bytes + 28);
  header.presence_mask = read_u32(bytes + 32);
  header.record_sequence = read_u64(bytes + 40);
  return true;
}

std::uint64_t StreamParser::structural_length(const Header& header) const {
  return static_cast<std::uint64_t>(kHeaderSize) +
         static_cast<std::uint64_t>(header.device_length) +
         static_cast<std::uint64_t>(kCoreSize) +
         static_cast<std::uint64_t>(header.extension_length) +
         static_cast<std::uint64_t>(kTrailerSize);
}

bool StreamParser::parse_extensions(const Header& header,
                                    std::size_t record_relative,
                                    std::vector<ExtensionField>& fields,
                                    std::string& detail) const {
  fields.clear();
  if (header.extension_count == 0 && header.extension_length == 0) {
    return true;
  }
  if (header.extension_count == 0 && header.extension_length != 0) {
    detail = "extension_bytes_without_declared_fields";
    return false;
  }
  if (header.extension_count != 0 && header.extension_length == 0) {
    detail = "extension_block_missing";
    return false;
  }

  const std::size_t extension_begin =
      record_relative +
      static_cast<std::size_t>(kHeaderSize) +
      static_cast<std::size_t>(header.device_length) +
      static_cast<std::size_t>(kCoreSize);
  const std::size_t extension_end =
      extension_begin + static_cast<std::size_t>(header.extension_length);
  std::size_t position = extension_begin;
  fields.reserve(std::min<std::size_t>(header.extension_count, 256));

  while (position < extension_end) {
    if (extension_end - position < 8U) {
      detail = "extension_field_header_overruns_declared_length";
      return false;
    }
    const std::uint8_t* tlv = buffer_.data() + position;
    ExtensionField field;
    field.field_id = tlv[0];
    const std::uint8_t type_value = tlv[1];
    field.reserved = read_u16(tlv + 2);
    field.length = read_u32(tlv + 4);
    if (field.length > extension_end - position - 8U) {
      detail = "extension_field_payload_overruns_declared_length";
      return false;
    }
    if (fields.size() >= header.extension_count) {
      detail = "extension_field_count_exceeds_declared_count";
      return false;
    }

    const std::uint8_t* value = tlv + 8;
    switch (static_cast<ExtensionType>(type_value)) {
      case ExtensionType::u32:
        if (field.length != 4U) {
          detail = "u32_extension_length_mismatch";
          return false;
        }
        field.type = ExtensionType::u32;
        field.unsigned_value = read_u32(value);
        break;
      case ExtensionType::i32:
        if (field.length != 4U) {
          detail = "i32_extension_length_mismatch";
          return false;
        }
        field.type = ExtensionType::i32;
        field.signed_value = read_i32(value);
        break;
      case ExtensionType::u64:
        if (field.length != 8U) {
          detail = "u64_extension_length_mismatch";
          return false;
        }
        field.type = ExtensionType::u64;
        field.unsigned_value = read_u64(value);
        break;
      case ExtensionType::text:
        field.type = ExtensionType::text;
        field.text.assign(reinterpret_cast<const char*>(value), field.length);
        break;
      default:
        detail = "unknown_extension_type";
        return false;
    }
    fields.push_back(std::move(field));
    position += 8U + static_cast<std::size_t>(field.length);
  }

  if (position != extension_end) {
    detail = "extension_block_length_mismatch";
    return false;
  }
  if (fields.size() < header.extension_count) {
    detail = "extension_block_missing_fields";
    return false;
  }
  if (fields.size() > header.extension_count) {
    detail = "extension_block_extra_fields";
    return false;
  }
  return true;
}

void StreamParser::note_cross_chunk(std::uint64_t start, std::uint32_t length) {
  if (current_feed_start_ != 0 && start < current_feed_start_ &&
      start + length > current_feed_start_) {
    summary_.cross_chunk_records += 1;
  }
}

void StreamParser::emit_reject(ScanMode& mode, RejectCategory category,
                               const std::string& detail,
                               const Header* header,
                               std::uint32_t declared_length) {
  RejectedRecord record;
  record.record_index = next_record_index_++;
  record.start_offset = absolute_offset();
  record.declared_length = declared_length;
  record.category = category;
  record.detail = detail;
  if (header != nullptr) {
    const std::uint8_t* bytes = buffer_.data() + cursor_;
    const std::size_t device_end =
        static_cast<std::size_t>(kHeaderSize) +
        static_cast<std::size_t>(header->device_length);
    if (device_end <= buffer_.size() - cursor_) {
      record.device_id.assign(
          reinterpret_cast<const char*>(bytes + kHeaderSize),
          header->device_length);
    }
    record.step_no = header->step_no;
  }
  note_cross_chunk(record.start_offset, declared_length);
  summary_.record_candidates += 1;
  summary_.rejected_records += 1;
  switch (category) {
    case RejectCategory::header_length_conflict:
      summary_.rejected_header_length_conflict += 1;
      break;
    case RejectCategory::extension_block_error:
      summary_.rejected_extension_block_error += 1;
      break;
    case RejectCategory::tail_truncated:
      summary_.rejected_tail_truncated += 1;
      break;
  }

  std::uint64_t contribution = initial_digest();
  digest_u64(contribution, record.record_index);
  digest_u64(contribution, record.start_offset);
  digest_u32(contribution, record.declared_length);
  digest_u8(contribution,
            static_cast<std::uint8_t>(record.category));
  digest_bytes(contribution, record.detail.data(),
               record.detail.size());
  digest_bytes(contribution, record.device_id.data(),
               record.device_id.size());
  digest_u32(contribution, record.step_no);
  summary_.rejected_digest ^= finish_digest(contribution);

  if (sink_ != nullptr) {
    sink_->on_reject(record);
  }
  emit_reject_retransmit(record);
  mode = ScanMode::after_reject;
}

void StreamParser::emit_accept(const Header& header,
                               std::size_t record_relative,
                               std::vector<ExtensionField> fields) {
  const std::size_t device_begin =
      record_relative + static_cast<std::size_t>(kHeaderSize);
  const std::size_t core_begin =
      device_begin + static_cast<std::size_t>(header.device_length);
  const std::uint8_t* device = buffer_.data() + device_begin;
  const std::uint8_t* core = buffer_.data() + core_begin;

  AcceptedRecord record;
  record.record_index = next_record_index_++;
  record.start_offset = absolute_offset();
  record.record_length = header.record_length;
  record.record_sequence = header.record_sequence;
  record.device_id.assign(reinterpret_cast<const char*>(device),
                          header.device_length);
  record.step_no = header.step_no;
  record.load_rate_milli = read_i32(core + 0);
  record.vacuum_milli_pa = read_i32(core + 4);
  record.temperature_centi_c = read_i32(core + 8);
  record.hold_seconds = read_u32(core + 12);
  record.presence_mask = header.presence_mask & kParamAll;
  record.missing_mask = kParamAll & ~record.presence_mask;
  record.extensions = std::move(fields);

  note_cross_chunk(record.start_offset, record.record_length);
  summary_.record_candidates += 1;
  summary_.accepted_records += 1;
  summary_.extension_fields +=
      static_cast<std::uint64_t>(record.extensions.size());
  if (record.missing_mask != 0) {
    summary_.accepted_with_missing_parameters += 1;
  }

  std::uint64_t contribution = initial_digest();
  digest_u64(contribution, record.record_index);
  digest_u64(contribution, record.start_offset);
  digest_u32(contribution, record.record_length);
  digest_u64(contribution, record.record_sequence);
  digest_bytes(contribution, record.device_id.data(),
               record.device_id.size());
  digest_u32(contribution, record.step_no);
  digest_i32(contribution, record.load_rate_milli);
  digest_i32(contribution, record.vacuum_milli_pa);
  digest_i32(contribution, record.temperature_centi_c);
  digest_u32(contribution, record.hold_seconds);
  digest_u32(contribution, record.presence_mask);
  digest_u32(contribution, record.missing_mask);
  digest_u32(contribution,
             static_cast<std::uint32_t>(record.extensions.size()));
  for (const ExtensionField& field : record.extensions) {
    digest_u8(contribution, field.field_id);
    digest_u8(contribution,
              static_cast<std::uint8_t>(field.type));
    digest_u32(contribution, field.length);
    switch (field.type) {
      case ExtensionType::u32:
        digest_u32(contribution,
                   static_cast<std::uint32_t>(field.unsigned_value));
        break;
      case ExtensionType::i32:
        digest_i32(contribution,
                   static_cast<std::int32_t>(field.signed_value));
        break;
      case ExtensionType::u64:
        digest_u64(contribution, field.unsigned_value);
        break;
      case ExtensionType::text:
        digest_bytes(contribution, field.text.data(),
                     field.text.size());
        break;
    }
  }
  summary_.accepted_digest ^= finish_digest(contribution);

  if (sink_ != nullptr) {
    sink_->on_accept(record);
  }
  maybe_emit_retransmit(record);
}

void StreamParser::maybe_emit_retransmit(const AcceptedRecord& record) {
  if (record.missing_mask == 0) {
    return;
  }
  RetransmitItem item;
  item.record_index = record.record_index;
  item.start_offset = record.start_offset;
  item.device_id = record.device_id;
  item.step_no = record.step_no;
  item.scope = "missing_parameters";
  item.reason = "record_accepted_with_missing_parameters";
  for (std::uint8_t bit = 0; bit < 4; ++bit) {
    if ((record.missing_mask & (1U << bit)) != 0U) {
      item.missing_fields.push_back(
          param_field_name(static_cast<ParamField>(bit)));
    }
  }
  summary_.retransmit_entries += 1;
  if (sink_ != nullptr) {
    sink_->on_retransmit(item);
  }
}

void StreamParser::emit_reject_retransmit(const RejectedRecord& record) {
  RetransmitItem item;
  item.record_index = record.record_index;
  item.start_offset = record.start_offset;
  item.device_id = record.device_id;
  item.step_no = record.step_no;
  item.scope = "rejected_record";
  item.reason = std::string("record_rejected:") +
                reject_category_name(record.category) + ":" + record.detail;
  item.missing_fields = {"load_rate", "vacuum", "temperature",
                         "hold_duration"};
  if (record.category == RejectCategory::extension_block_error) {
    item.conflicting_fields.push_back("extension_block");
  } else if (record.category == RejectCategory::header_length_conflict) {
    item.conflicting_fields.push_back("record_header");
  }
  summary_.retransmit_entries += 1;
  if (sink_ != nullptr) {
    sink_->on_retransmit(item);
  }
}

void StreamParser::drain(bool at_eof) {
  while (true) {
    if (cursor_ >= buffer_.size()) {
      if (at_eof) {
        return;
      }
      return;
    }

    std::size_t magic_position = 0;
    if (!find_magic(magic_position)) {
      const std::size_t remaining = buffer_.size() - cursor_;
      if (at_eof) {
        discard_prefix(remaining, scan_mode_);
        return;
      }
      const std::size_t keep = std::min<std::size_t>(remaining, 3);
      const std::size_t discard = remaining - keep;
      discard_prefix(discard, scan_mode_);
      return;
    }

    if (magic_position > cursor_) {
      discard_prefix(magic_position - cursor_, scan_mode_);
    }

    const std::size_t remaining = buffer_.size() - cursor_;
    if (remaining < kHeaderSize) {
      if (!at_eof) {
        return;
      }
      const std::uint8_t* current = buffer_.data() + cursor_;
      if (same_prefix(current, remaining, kMagicBytes)) {
        Header empty_header;
        emit_reject(scan_mode_, RejectCategory::tail_truncated,
                    "header_incomplete_at_eof", &empty_header, 0);
        discard_prefix(remaining, ScanMode::after_reject);
      } else {
        discard_prefix(remaining, scan_mode_);
      }
      return;
    }

    Header header;
    if (!decode_header(header)) {
      discard_prefix(1, scan_mode_);
      continue;
    }

    const std::uint64_t structural = structural_length(header);
    if (structural > std::numeric_limits<std::uint32_t>::max() ||
        header.record_length > options_.max_record_bytes) {
      emit_reject(scan_mode_,
                  RejectCategory::header_length_conflict,
                  "declared_record_length_exceeds_cap_or_overflows", &header,
                  header.record_length);
      discard_prefix(1, ScanMode::after_reject);
      continue;
    }

    if (structural != static_cast<std::uint64_t>(header.record_length)) {
      if (at_eof &&
          remaining < static_cast<std::size_t>(header.record_length)) {
        emit_reject(scan_mode_, RejectCategory::tail_truncated,
                    "record_incomplete_at_eof", &header,
                    header.record_length);
        discard_prefix(remaining, ScanMode::after_reject);
        return;
      }
      if (remaining < static_cast<std::size_t>(header.record_length)) {
        return;
      }
      emit_reject(scan_mode_, RejectCategory::header_length_conflict,
                  "declared_length_differs_from_structural_length", &header,
                  header.record_length);
      discard_prefix(1, ScanMode::after_reject);
      continue;
    }

    if (remaining < static_cast<std::size_t>(header.record_length)) {
      if (!at_eof) {
        return;
      }
      emit_reject(scan_mode_, RejectCategory::tail_truncated,
                  "record_incomplete_at_eof", &header, header.record_length);
      discard_prefix(remaining, ScanMode::after_reject);
      return;
    }

    const std::size_t record_relative = cursor_;
    const std::uint8_t* record = buffer_.data() + record_relative;
    const std::size_t trailer_position =
        static_cast<std::size_t>(header.record_length) -
        static_cast<std::size_t>(kTrailerSize);
    const std::uint32_t trailer_crc =
        read_u32(record + trailer_position + 4);
    const std::uint32_t actual_record_crc =
        crc32_ieee(record, trailer_position);
    if (read_u32(record + trailer_position) != kTrailerMagic ||
        trailer_crc != actual_record_crc) {
      emit_reject(scan_mode_, RejectCategory::header_length_conflict,
                  "trailer_or_record_crc_does_not_match_declared_length",
                  &header, header.record_length);
      discard_prefix(1, ScanMode::after_reject);
      continue;
    }

    const std::size_t payload_begin = kHeaderSize;
    const std::uint32_t actual_payload_crc =
        crc32_ieee(record + payload_begin,
                   trailer_position - payload_begin);
    if (actual_payload_crc != header.payload_crc32) {
      emit_reject(scan_mode_, RejectCategory::header_length_conflict,
                  "payload_crc_mismatch", &header, header.record_length);
      discard_prefix(1, ScanMode::after_reject);
      continue;
    }

    std::vector<ExtensionField> fields;
    std::string extension_detail;
    if (!parse_extensions(header, record_relative, fields,
                          extension_detail)) {
      emit_reject(scan_mode_, RejectCategory::extension_block_error,
                  extension_detail, &header, header.record_length);
      consume_bytes(header.record_length);
      scan_mode_ = ScanMode::normal;
      continue;
    }

    emit_accept(header, record_relative, std::move(fields));
    consume_bytes(header.record_length);
    scan_mode_ = ScanMode::normal;
  }
}

}  // namespace tvstep
