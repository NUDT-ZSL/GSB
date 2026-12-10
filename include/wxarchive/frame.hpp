#pragma once

#include "wxarchive/types.hpp"

#include <array>
#include <cstddef>
#include <cstdint>
#include <span>
#include <string_view>

namespace wxarchive {

std::uint32_t crc32(std::span<const std::uint8_t> data,
                    std::uint32_t seed = 0) noexcept;
std::uint32_t crc32(std::string_view data, std::uint32_t seed = 0) noexcept;

std::array<std::uint8_t, kWxFrameHeaderSize> encode_frame_header(
    const FrameHeader& header);
bool decode_frame_header(std::span<const std::uint8_t> bytes,
                         FrameHeader& header, std::string* error = nullptr);

std::array<std::uint8_t, kWxIndexHeaderSize> encode_index_header(
    std::uint32_t magic, std::uint64_t record_count);
bool decode_index_header(std::span<const std::uint8_t> bytes,
                         std::uint32_t expected_magic,
                         std::uint64_t& record_count,
                         std::string* error = nullptr);

std::array<std::uint8_t, kWxIndexRecordSize> encode_index_record(
    const IndexRecord& record);
bool decode_index_record(std::span<const std::uint8_t> bytes,
                         IndexRecord& record, std::string* error = nullptr);

}  // namespace wxarchive
