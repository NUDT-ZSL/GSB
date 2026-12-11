#pragma once

#include <cstddef>
#include <cstdint>
#include <string>
#include <string_view>

namespace gsb {

inline constexpr char kMagic[4] = {'G', 'S', 'B', '1'};
inline constexpr std::uint16_t kVersion = 1;
inline constexpr std::uint32_t kHeaderSize = 64;
inline constexpr std::uint32_t kRecordHeaderSize = 24;
inline constexpr std::uint16_t kFlagFixedWidth = 1U << 0;

struct FileHeader {
    std::uint16_t version = 0;
    std::uint16_t header_size = 0;
    std::uint8_t point_width = 0;
    std::uint16_t flags = 0;
    std::uint32_t label_count = 0;
    std::uint64_t sample_count = 0;
    std::uint32_t points_per_sample = 0;
    std::uint32_t record_header_size = 0;
    std::uint64_t point_total = 0;
    std::uint64_t payload_bytes = 0;
};

std::uint16_t load_le16(const std::uint8_t* p) noexcept;
std::uint32_t load_le32(const std::uint8_t* p) noexcept;
std::uint64_t load_le64(const std::uint8_t* p) noexcept;

void store_le16(std::uint8_t* p, std::uint16_t v) noexcept;
void store_le32(std::uint8_t* p, std::uint32_t v) noexcept;
void store_le64(std::uint8_t* p, std::uint64_t v) noexcept;

bool parse_header(const std::uint8_t* data, std::size_t size, FileHeader& out,
                  std::string& error);
void write_header(std::uint8_t* out, const FileHeader& header) noexcept;

bool expected_record_stride(const FileHeader& header, std::uint64_t& stride,
                            std::string& error);
bool validate_header(const FileHeader& header, std::uint64_t file_size,
                     std::uint32_t max_label_count, std::string& error);

std::string_view reject_reason_name(std::uint8_t status) noexcept;

}  // namespace gsb
