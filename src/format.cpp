#include "gsb/format.hpp"

#include <array>
#include <limits>

namespace gsb {
namespace {

bool checked_add(std::uint64_t a, std::uint64_t b, std::uint64_t& out) {
    if (a > std::numeric_limits<std::uint64_t>::max() - b) {
        return false;
    }
    out = a + b;
    return true;
}

bool checked_mul(std::uint64_t a, std::uint64_t b, std::uint64_t& out) {
    if (a != 0 && b > std::numeric_limits<std::uint64_t>::max() / a) {
        return false;
    }
    out = a * b;
    return true;
}

}  // namespace

std::uint16_t load_le16(const std::uint8_t* p) noexcept {
    return static_cast<std::uint16_t>(p[0]) |
           static_cast<std::uint16_t>(static_cast<std::uint16_t>(p[1]) << 8U);
}

std::uint32_t load_le32(const std::uint8_t* p) noexcept {
    return static_cast<std::uint32_t>(p[0]) |
           (static_cast<std::uint32_t>(p[1]) << 8U) |
           (static_cast<std::uint32_t>(p[2]) << 16U) |
           (static_cast<std::uint32_t>(p[3]) << 24U);
}

std::uint64_t load_le64(const std::uint8_t* p) noexcept {
    return static_cast<std::uint64_t>(load_le32(p)) |
           (static_cast<std::uint64_t>(load_le32(p + 4)) << 32U);
}

void store_le16(std::uint8_t* p, std::uint16_t v) noexcept {
    p[0] = static_cast<std::uint8_t>(v);
    p[1] = static_cast<std::uint8_t>(v >> 8U);
}

void store_le32(std::uint8_t* p, std::uint32_t v) noexcept {
    p[0] = static_cast<std::uint8_t>(v);
    p[1] = static_cast<std::uint8_t>(v >> 8U);
    p[2] = static_cast<std::uint8_t>(v >> 16U);
    p[3] = static_cast<std::uint8_t>(v >> 24U);
}

void store_le64(std::uint8_t* p, std::uint64_t v) noexcept {
    store_le32(p, static_cast<std::uint32_t>(v));
    store_le32(p + 4, static_cast<std::uint32_t>(v >> 32U));
}

bool parse_header(const std::uint8_t* data, std::size_t size, FileHeader& out,
                  std::string& error) {
    if (size < kHeaderSize) {
        error = "file is smaller than the 64-byte header";
        return false;
    }
    for (std::size_t i = 0; i < sizeof(kMagic); ++i) {
        if (data[i] != static_cast<std::uint8_t>(kMagic[i])) {
            error = "bad magic; expected GSB1";
            return false;
        }
    }

    FileHeader h;
    h.version = load_le16(data + 4);
    h.header_size = load_le16(data + 6);
    h.point_width = data[8];
    h.flags = load_le16(data + 10);
    h.label_count = load_le32(data + 12);
    h.sample_count = load_le64(data + 16);
    h.points_per_sample = load_le32(data + 24);
    h.record_header_size = load_le32(data + 28);
    h.point_total = load_le64(data + 32);
    h.payload_bytes = load_le64(data + 40);
    out = h;
    return true;
}

void write_header(std::uint8_t* out, const FileHeader& h) noexcept {
    std::array<std::uint8_t, kHeaderSize> zeros{};
    for (std::size_t i = 0; i < zeros.size(); ++i) {
        out[i] = zeros[i];
    }
    for (std::size_t i = 0; i < sizeof(kMagic); ++i) {
        out[i] = static_cast<std::uint8_t>(kMagic[i]);
    }
    store_le16(out + 4, h.version);
    store_le16(out + 6, h.header_size);
    out[8] = h.point_width;
    out[9] = 0;
    store_le16(out + 10, h.flags);
    store_le32(out + 12, h.label_count);
    store_le64(out + 16, h.sample_count);
    store_le32(out + 24, h.points_per_sample);
    store_le32(out + 28, h.record_header_size);
    store_le64(out + 32, h.point_total);
    store_le64(out + 40, h.payload_bytes);
}

bool expected_record_stride(const FileHeader& header, std::uint64_t& stride,
                            std::string& error) {
    std::uint64_t point_bytes = 0;
    if (!checked_mul(header.points_per_sample, header.point_width, point_bytes)) {
        error = "point payload size overflows";
        return false;
    }
    if (!checked_add(header.record_header_size, point_bytes, stride)) {
        error = "record stride overflows";
        return false;
    }
    if (stride == 0) {
        error = "record stride is zero";
        return false;
    }
    return true;
}

bool validate_header(const FileHeader& h, std::uint64_t file_size,
                     std::uint32_t max_label_count, std::string& error) {
    if (h.version != kVersion) {
        error = "unsupported format version";
        return false;
    }
    if (h.header_size != kHeaderSize) {
        error = "unsupported header size";
        return false;
    }
    if (h.point_width != 1 && h.point_width != 2 && h.point_width != 4) {
        error = "point_width must be 1, 2, or 4";
        return false;
    }
    if ((h.flags & kFlagFixedWidth) == 0) {
        error = "fixed-width flag is required";
        return false;
    }
    if (h.record_header_size != kRecordHeaderSize) {
        error = "record_header_size must be 24";
        return false;
    }
    if (h.label_count == 0 || h.label_count > max_label_count) {
        error = "label_count is zero or exceeds the configured limit";
        return false;
    }
    if (h.points_per_sample > (1U << 24U)) {
        error = "points_per_sample exceeds 16 MiB";
        return false;
    }

    std::uint64_t stride = 0;
    if (!expected_record_stride(h, stride, error)) {
        return false;
    }

    std::uint64_t expected_points = 0;
    if (!checked_mul(h.sample_count, h.points_per_sample, expected_points)) {
        error = "sample_count * points_per_sample overflows";
        return false;
    }
    if (h.point_total != expected_points) {
        error = "point_total does not match sample_count * points_per_sample";
        return false;
    }

    std::uint64_t expected_payload = 0;
    if (!checked_mul(h.sample_count, stride, expected_payload)) {
        error = "sample_count * record_stride overflows";
        return false;
    }
    if (h.payload_bytes != expected_payload) {
        error = "payload_bytes does not match sample_count * record_stride";
        return false;
    }

    std::uint64_t expected_file = 0;
    if (!checked_add(h.header_size, expected_payload, expected_file)) {
        error = "file size overflows";
        return false;
    }
    if (file_size != expected_file) {
        error = "file size does not match declared fixed-width layout";
        return false;
    }
    return true;
}

std::string_view reject_reason_name(std::uint8_t status) noexcept {
    switch (status) {
        case 0:
            return "counted";
        case 1:
            return "label_out_of_range";
        case 2:
            return "empty_points";
        case 3:
            return "padding_nonzero";
        case 4:
            return "invalid_point_length";
        default:
            return "unknown";
    }
}

}  // namespace gsb
