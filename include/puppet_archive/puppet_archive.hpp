#pragma once

#include <cstddef>
#include <cstdint>
#include <functional>
#include <optional>
#include <string>
#include <vector>

namespace puppet_archive {

inline constexpr char kArchiveMagic[8] = {'P', 'U', 'P', 'A', 'R', 'C', '0', '1'};
inline constexpr char kEndMagic[8] = {'P', 'U', 'P', 'E', 'N', 'D', '0', '1'};
inline constexpr char kMemberMagic[8] = {'P', 'U', 'P', 'M', 'E', 'M', '0', '1'};
inline constexpr char kBlockMagic[4] = {'P', 'B', 'L', 'K'};

inline constexpr uint32_t kArchiveHeaderSize = 32;
inline constexpr uint32_t kEndMarkerSize = 40;
inline constexpr uint32_t kMemberHeaderSize = 64;
inline constexpr uint32_t kBlockHeaderSize = 48;

enum class ErrorCode {
    None = 0,
    BadArchiveMagic,
    BadMemberMagic,
    BadBlockMagic,
    EndMarkerMissing,
    EndMarkerInvalid,
    VarintTruncated,
    VarintOverflow,
    FieldTruncated,
    LengthMismatch,
    ChecksumMismatch,
    UnknownOpcode,
    UnknownEncoding,
    DictionaryReference,
    DictionaryCycle,
    ExpansionBudget,
    NestingDepth,
    TruncatedFrame,
    UnsupportedVersion,
    InvalidArgument,
    IoError,
    TrailingData
};

const char* error_code_name(ErrorCode code);
const char* error_code_message(ErrorCode code);

struct Location {
    uint64_t archive_offset = 0;
    uint64_t member_offset = 0;
    uint64_t block_index = UINT64_MAX;
    uint64_t block_offset = UINT64_MAX;
    uint64_t payload_offset = UINT64_MAX;
    uint64_t record_offset = UINT64_MAX;
    uint64_t update_order = UINT64_MAX;
    uint64_t entry_id = UINT64_MAX;
    uint64_t field_offset = UINT64_MAX;
    uint64_t expected = UINT64_MAX;
    uint64_t actual = UINT64_MAX;
    std::string phase;
};

struct CycleNode {
    uint64_t update_order = 0;
    uint64_t entry_id = 0;
    uint64_t block_index = 0;
    uint64_t block_offset = 0;
    uint64_t record_offset = 0;
    uint64_t ref_entry_id = UINT64_MAX;
    bool closing = false;
};

struct CycleInfo {
    uint64_t block_index = 0;
    uint64_t block_offset = 0;
    uint64_t update_order = 0;
    uint64_t entry_id = 0;
    std::vector<CycleNode> chain;
    std::string chain_text;
};

struct OverlapInfo {
    uint64_t block_index = 0;
    uint64_t block_offset = 0;
    uint64_t record_offset = 0;
    uint64_t update_order_a = 0;
    uint64_t entry_id_a = 0;
    uint64_t offset_a = 0;
    uint64_t length_a = 0;
    uint64_t update_order_b = 0;
    uint64_t entry_id_b = 0;
    uint64_t offset_b = 0;
    uint64_t length_b = 0;
    uint64_t overlap_offset = 0;
    uint64_t overlap_length = 0;
    std::string kind = "dictionary_table_interval";
};

struct ReferenceTrace {
    uint64_t payload_offset = 0;
    uint64_t length = 0;
    uint64_t dictionary_offset = 0;
};

struct BlockResult {
    uint32_t block_index = 0;
    uint32_t depth = 0;
    uint32_t parent_block_index = UINT32_MAX;
    uint32_t encoding = 0;
    uint32_t flags = 0;
    uint64_t offset = 0;
    uint64_t payload_length = 0;
    uint64_t declared_decoded_length = 0;
    uint64_t actual_decoded_length = 0;
    uint32_t payload_crc32 = 0;
    bool header_crc_valid = false;
    bool payload_crc_valid = false;
    uint64_t literal_bytes = 0;
    uint64_t reference_bytes = 0;
    uint64_t reference_count = 0;
    uint64_t update_count = 0;
    std::vector<ReferenceTrace> references;
};

enum class FieldKind {
    String,
    UIntList,
    IntList,
    Bytes,
    JointList
};

struct FieldValue {
    uint16_t tag = 0;
    std::string name;
    FieldKind kind = FieldKind::String;
    std::string text;
    std::vector<uint64_t> uints;
    std::vector<int64_t> ints;
    std::vector<FieldValue> children;
    uint32_t crc32 = 0;
    uint32_t source_block_index = UINT32_MAX;
    uint32_t source_depth = 0;
};

struct MemberResult {
    uint32_t ordinal = 0;
    std::string member_id;
    int64_t program_time_ms = 0;
    uint16_t tool_version = 1;
    uint32_t flags = 0;
    uint64_t member_start_archive_offset = 0;
    uint64_t member_size = 0;
    uint64_t declared_uncompressed_size = 0;
    uint64_t expansion_bytes = 0;
    uint64_t budget_limit = 0;
    uint64_t decode_ns = 0;
    std::string verdict = "ok";
    ErrorCode error = ErrorCode::None;
    std::string error_code;
    std::string reason;
    Location location;
    std::string repro_hex;
    uint64_t repro_start = 0;
    std::vector<BlockResult> blocks;
    std::vector<CycleInfo> cycles;
    std::vector<OverlapInfo> overlaps;
    std::vector<FieldValue> fields;
    uint32_t field_crc32 = 0;
    bool completed = true;
};

struct ArchiveError {
    ErrorCode code = ErrorCode::None;
    std::string error_code;
    std::string reason;
    Location location;
    std::string repro_hex;
    uint64_t repro_start = 0;
    uint64_t file_size = 0;
};

struct ArchiveSummary {
    uint64_t file_size = 0;
    uint32_t header_member_count = 0;
    uint64_t members_seen = 0;
    uint64_t ok_count = 0;
    uint64_t overlap_count = 0;
    uint64_t rejected_count = 0;
    uint64_t cycle_count = 0;
    uint64_t budget_count = 0;
    std::optional<ArchiveError> archive_error;
};

struct DecodeOptions {
    uint64_t budget_numerator = 105;
    uint64_t budget_denominator = 100;
    uint64_t hard_expansion_bytes = 64ULL * 1024ULL * 1024ULL;
    uint64_t max_member_bytes = 32ULL * 1024ULL * 1024ULL;
    uint32_t max_nesting_depth = 128;
    size_t repro_bytes = 112;
    bool parse_fields = true;
};

uint32_t crc32_ieee(const uint8_t* data, size_t size);
uint32_t crc32_ieee(const std::string& data);
std::string hex_encode(const uint8_t* data, size_t size);
std::string hex_encode(const std::string& data);

class PuppetDecoder {
public:
    explicit PuppetDecoder(DecodeOptions options = {});

    ArchiveSummary decode_file(const std::string& path,
                               const std::function<void(const MemberResult&)>& sink) const;

    MemberResult decode_member(const std::vector<uint8_t>& member_bytes,
                               uint32_t ordinal,
                               uint64_t member_start_archive_offset) const;

    const DecodeOptions& options() const { return options_; }

private:
    DecodeOptions options_;
};

std::string member_result_json(const MemberResult& result, bool full_fields = true);
std::string archive_error_json(const ArchiveError& error);

struct MemberSpan {
    uint32_t ordinal = 0;
    uint64_t archive_offset = 0;
    uint64_t member_size = 0;
    std::string member_id;
};

struct ArchiveIndex {
    uint64_t file_size = 0;
    uint32_t member_count = 0;
    std::vector<MemberSpan> members;
    uint64_t end_marker_offset = 0;
};

ArchiveIndex index_archive(const std::string& path);
uint64_t split_archive(const std::string& input_path,
                       const std::string& output_directory,
                       uint32_t batch_size);

}  // namespace puppet_archive
