#include "wxarchive/frame.hpp"

#include <algorithm>
#include <array>
#include <cstring>
#include <limits>

namespace wxarchive {
namespace {

void put_u16(std::uint8_t* out, std::uint16_t value) {
  out[0] = static_cast<std::uint8_t>(value & 0xffU);
  out[1] = static_cast<std::uint8_t>((value >> 8U) & 0xffU);
}

void put_u32(std::uint8_t* out, std::uint32_t value) {
  out[0] = static_cast<std::uint8_t>(value & 0xffU);
  out[1] = static_cast<std::uint8_t>((value >> 8U) & 0xffU);
  out[2] = static_cast<std::uint8_t>((value >> 16U) & 0xffU);
  out[3] = static_cast<std::uint8_t>((value >> 24U) & 0xffU);
}

void put_u64(std::uint8_t* out, std::uint64_t value) {
  for (int i = 0; i < 8; ++i) {
    out[i] = static_cast<std::uint8_t>((value >> (8U * i)) & 0xffU);
  }
}

void put_i32(std::uint8_t* out, std::int32_t value) {
  put_u32(out, static_cast<std::uint32_t>(value));
}

std::uint16_t get_u16(const std::uint8_t* in) {
  return static_cast<std::uint16_t>(in[0]) |
         static_cast<std::uint16_t>(in[1]) << 8U;
}

std::uint32_t get_u32(const std::uint8_t* in) {
  return static_cast<std::uint32_t>(in[0]) |
         static_cast<std::uint32_t>(in[1]) << 8U |
         static_cast<std::uint32_t>(in[2]) << 16U |
         static_cast<std::uint32_t>(in[3]) << 24U;
}

std::uint64_t get_u64(const std::uint8_t* in) {
  std::uint64_t value = 0;
  for (int i = 0; i < 8; ++i) {
    value |= static_cast<std::uint64_t>(in[i]) << (8U * i);
  }
  return value;
}

std::int32_t get_i32(const std::uint8_t* in) {
  return static_cast<std::int32_t>(get_u32(in));
}

void set_error(std::string* error, const char* text) {
  if (error != nullptr) {
    *error = text;
  }
}

}  // namespace

std::uint32_t crc32(std::span<const std::uint8_t> data,
                    std::uint32_t seed) noexcept {
  static const std::array<std::uint32_t, 256> table = [] {
    std::array<std::uint32_t, 256> result{};
    for (std::uint32_t i = 0; i < 256; ++i) {
      std::uint32_t value = i;
      for (int bit = 0; bit < 8; ++bit) {
        value = (value & 1U) != 0U ? 0xedb88320U ^ (value >> 1U) : value >> 1U;
      }
      result[i] = value;
    }
    return result;
  }();

  std::uint32_t value = ~seed;
  for (std::uint8_t byte : data) {
    value = table[(value ^ byte) & 0xffU] ^ (value >> 8U);
  }
  return ~value;
}

std::uint32_t crc32(std::string_view data, std::uint32_t seed) noexcept {
  return crc32(
      std::span<const std::uint8_t>(
          reinterpret_cast<const std::uint8_t*>(data.data()), data.size()),
      seed);
}

std::array<std::uint8_t, kWxFrameHeaderSize> encode_frame_header(
    const FrameHeader& header) {
  std::array<std::uint8_t, kWxFrameHeaderSize> bytes{};
  put_u32(bytes.data() + 0, kWxFrameMagic);
  put_u16(bytes.data() + 4, header.version);
  put_u16(bytes.data() + 6, header.header_size);
  put_u64(bytes.data() + 8, header.arrival_seq);
  put_u32(bytes.data() + 16, header.payload_length);
  put_u16(bytes.data() + 20, static_cast<std::uint16_t>(header.message_type));
  put_u16(bytes.data() + 22, 0);
  put_u32(bytes.data() + 24, header.flags);
  put_u32(bytes.data() + 28, header.field_presence);
  put_i32(bytes.data() + 32, header.time_ddhhmm);
  put_i32(bytes.data() + 36, header.wind_direction_deg);
  put_i32(bytes.data() + 40, header.wind_speed_x10);
  put_i32(bytes.data() + 44, header.wind_gust_x10);
  put_i32(bytes.data() + 48, header.visibility_scaled);
  put_i32(bytes.data() + 52, header.qnh_scaled);
  put_u32(bytes.data() + 56, header.payload_crc32);
  const std::uint32_t header_crc =
      crc32(std::span<const std::uint8_t>(bytes.data(), 60));
  put_u32(bytes.data() + 60, header_crc);
  return bytes;
}

bool decode_frame_header(std::span<const std::uint8_t> bytes,
                         FrameHeader& header, std::string* error) {
  if (bytes.size() != kWxFrameHeaderSize) {
    set_error(error, "frame header size mismatch");
    return false;
  }
  if (get_u32(bytes.data()) != kWxFrameMagic) {
    set_error(error, "frame magic mismatch");
    return false;
  }
  header.version = get_u16(bytes.data() + 4);
  header.header_size = get_u16(bytes.data() + 6);
  if (header.version != kWxFormatVersion ||
      header.header_size != kWxFrameHeaderSize) {
    set_error(error, "unsupported frame version");
    return false;
  }
  const std::uint32_t stored_crc = get_u32(bytes.data() + 60);
  const std::uint32_t actual_crc =
      crc32(std::span<const std::uint8_t>(bytes.data(), 60));
  if (stored_crc != actual_crc) {
    set_error(error, "frame header crc mismatch");
    return false;
  }
  header.arrival_seq = get_u64(bytes.data() + 8);
  header.payload_length = get_u32(bytes.data() + 16);
  const std::uint16_t type = get_u16(bytes.data() + 20);
  if (type > static_cast<std::uint16_t>(MessageType::speci)) {
    set_error(error, "unknown message type");
    return false;
  }
  header.message_type = static_cast<MessageType>(type);
  header.flags = get_u32(bytes.data() + 24);
  header.field_presence = get_u32(bytes.data() + 28);
  header.time_ddhhmm = get_i32(bytes.data() + 32);
  header.wind_direction_deg = get_i32(bytes.data() + 36);
  header.wind_speed_x10 = get_i32(bytes.data() + 40);
  header.wind_gust_x10 = get_i32(bytes.data() + 44);
  header.visibility_scaled = get_i32(bytes.data() + 48);
  header.qnh_scaled = get_i32(bytes.data() + 52);
  header.payload_crc32 = get_u32(bytes.data() + 56);
  header.header_crc32 = stored_crc;
  return true;
}

std::array<std::uint8_t, kWxIndexHeaderSize> encode_index_header(
    std::uint32_t magic, std::uint64_t record_count) {
  std::array<std::uint8_t, kWxIndexHeaderSize> bytes{};
  put_u32(bytes.data() + 0, magic);
  put_u16(bytes.data() + 4, kWxFormatVersion);
  put_u16(bytes.data() + 6, kWxIndexRecordSize);
  put_u64(bytes.data() + 8, record_count);
  put_u64(bytes.data() + 16, 0);
  put_u64(bytes.data() + 24, 0);
  return bytes;
}

bool decode_index_header(std::span<const std::uint8_t> bytes,
                         std::uint32_t expected_magic,
                         std::uint64_t& record_count, std::string* error) {
  if (bytes.size() != kWxIndexHeaderSize) {
    set_error(error, "index header size mismatch");
    return false;
  }
  if (get_u32(bytes.data()) != expected_magic) {
    set_error(error, "index magic mismatch");
    return false;
  }
  if (get_u16(bytes.data() + 4) != kWxFormatVersion ||
      get_u16(bytes.data() + 6) != kWxIndexRecordSize) {
    set_error(error, "unsupported index version");
    return false;
  }
  record_count = get_u64(bytes.data() + 8);
  return true;
}

std::array<std::uint8_t, kWxIndexRecordSize> encode_index_record(
    const IndexRecord& record) {
  std::array<std::uint8_t, kWxIndexRecordSize> bytes{};
  put_u32(bytes.data() + 0, static_cast<std::uint32_t>(record.status));
  put_u32(bytes.data() + 4, static_cast<std::uint32_t>(record.reason));
  put_u64(bytes.data() + 8, record.arrival_seq);
  put_u64(bytes.data() + 16, record.frame_ordinal);
  put_u64(bytes.data() + 24, record.offset);
  put_u64(bytes.data() + 32, record.length);
  put_u32(bytes.data() + 40, record.payload_crc32);
  put_u32(bytes.data() + 44, record.field_presence);
  put_i32(bytes.data() + 48, record.time_ddhhmm);
  put_i32(bytes.data() + 52, record.wind_direction_deg);
  put_i32(bytes.data() + 56, record.wind_speed_x10);
  put_i32(bytes.data() + 60, record.wind_gust_x10);
  put_i32(bytes.data() + 64, record.visibility_scaled);
  put_i32(bytes.data() + 68, record.qnh_scaled);
  put_u32(bytes.data() + 72, record.flags);
  put_u16(bytes.data() + 76, static_cast<std::uint16_t>(record.message_type));
  put_u16(bytes.data() + 78, 0);
  return bytes;
}

bool decode_index_record(std::span<const std::uint8_t> bytes,
                         IndexRecord& record, std::string* error) {
  if (bytes.size() != kWxIndexRecordSize) {
    set_error(error, "index record size mismatch");
    return false;
  }
  const std::uint32_t status = get_u32(bytes.data() + 0);
  const std::uint32_t reason = get_u32(bytes.data() + 4);
  if (status > static_cast<std::uint32_t>(IndexStatus::rejected_uncodable)) {
    set_error(error, "unknown index status");
    return false;
  }
  if (reason > static_cast<std::uint32_t>(Reason::internal_error)) {
    set_error(error, "unknown index reason");
    return false;
  }
  record.status = static_cast<IndexStatus>(status);
  record.reason = static_cast<Reason>(reason);
  record.arrival_seq = get_u64(bytes.data() + 8);
  record.frame_ordinal = get_u64(bytes.data() + 16);
  record.offset = get_u64(bytes.data() + 24);
  record.length = get_u64(bytes.data() + 32);
  record.payload_crc32 = get_u32(bytes.data() + 40);
  record.field_presence = get_u32(bytes.data() + 44);
  record.time_ddhhmm = get_i32(bytes.data() + 48);
  record.wind_direction_deg = get_i32(bytes.data() + 52);
  record.wind_speed_x10 = get_i32(bytes.data() + 56);
  record.wind_gust_x10 = get_i32(bytes.data() + 60);
  record.visibility_scaled = get_i32(bytes.data() + 64);
  record.qnh_scaled = get_i32(bytes.data() + 68);
  record.flags = get_u32(bytes.data() + 72);
  const std::uint16_t type = get_u16(bytes.data() + 76);
  if (type > static_cast<std::uint16_t>(MessageType::speci)) {
    set_error(error, "unknown index message type");
    return false;
  }
  record.message_type = static_cast<MessageType>(type);
  return true;
}

}  // namespace wxarchive
