#pragma once

#include <cstdint>
#include <string>
#include <vector>

namespace tilecheck {

inline constexpr char kMagic[8] = {'W', 'T', 'L', 'T', 'B', 'L', 'K', '1'};
inline constexpr uint16_t kFormatVersion = 1;
inline constexpr uint32_t kFixedHeaderSize = 64;
inline constexpr uint32_t kMinimumHeaderLength = 64;
inline constexpr uint32_t kTailSize = 4;
inline constexpr uint32_t kCrc32IeeeAlgorithm = 1;
inline constexpr uint32_t kMinimumEntryPayload = 1;
inline constexpr uint32_t kMaximumEntryPayload = 65536;
inline constexpr uint32_t kMinimumEntryCount = 1;
inline constexpr uint32_t kMaximumEntryCount = 4096;

enum class Verdict {
    Ok,
    ChecksumMismatch,
    EntryLengthOutOfRange,
    Truncated,
    AdaptationIncompatible,
    IoError,
};

enum class Segment {
    None,
    Header,
    HeaderPadding,
    LengthPrefix,
    RecordPayload,
    TailChecksum,
    Eof,
};

struct AdaptationInfo {
    bool magic_ok = false;
    bool version_ok = false;
    bool header_len_present = false;
    uint32_t header_len_declared = 0;
    uint32_t entry_offset_declared = 0;
    uint32_t entry_count_declared = 0;
    uint32_t checksum_algorithm = 0;
    uint64_t file_size = 0;
    bool fixed_header_available = false;
    bool header_len_at_least_fixed = false;
    bool header_len_four_byte_aligned = false;
    bool entry_offset_matches_header_len = false;
    bool entry_count_in_envelope = false;
    bool checksum_available = false;
    uint32_t stored_checksum = 0;
    uint32_t computed_checksum = 0;
    bool checksum_match = false;
    std::vector<std::string> reasons;
};

struct BlockResult {
    std::string block_id;
    std::string path;
    std::string cycle_id;
    uint64_t file_size = 0;
    Verdict verdict = Verdict::AdaptationIncompatible;
    Segment segment = Segment::None;
    bool has_error_location = false;
    uint64_t error_offset = 0;
    int64_t error_record_index = -1;
    uint32_t declared_entry_count = 0;
    uint32_t checked_entry_count = 0;
    uint32_t stored_checksum = 0;
    uint32_t computed_checksum = 0;
    AdaptationInfo adaptation;
    std::string message;
};

const char* verdict_name(Verdict verdict);
const char* segment_name(Segment segment);
std::string json_escape(const std::string& value);
std::string result_to_json(const BlockResult& result);

}  // namespace tilecheck
