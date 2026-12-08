#pragma once

#include <cstdint>
#include <cstdio>
#include <string>
#include <vector>

#include "gsb/BitStream.h"

namespace gsb {

inline constexpr char BATCH_MAGIC[8] = {'G', 'S', 'B', 'A', 'T', 'C', 'H', '1'};
inline constexpr char FRAME_SYNC[8] = {'G', 'S', 'F', '1', 'F', 'R', 'M', '1'};
inline constexpr char CANONICAL_MAGIC[4] = {'G', 'S', 'F', 'C'};

inline constexpr std::uint32_t FORMAT_VERSION = 1;
inline constexpr std::uint32_t BATCH_FIXED_HEADER_SIZE = 48;
inline constexpr std::uint32_t DIRECTORY_ENTRY_SIZE = 32;
inline constexpr std::uint32_t CANONICAL_PREFIX_SIZE = 32;
inline constexpr std::uint32_t MAX_CANONICAL_BYTES = 32U * 1024U * 1024U;

enum ContextMode : std::uint8_t {
    CONTEXT_GLOBAL = 0,
    CONTEXT_LOCAL_REDEFINE = 1,
    CONTEXT_RESTORE_GLOBAL = 2
};

struct OrganizationFields {
    std::uint32_t warp_count = 0;
    std::uint32_t weft_count = 0;
    std::uint32_t tie_up_count = 0;
    std::uint32_t draft_width = 0;
    std::uint32_t draft_height = 0;
    std::uint32_t draft_style = 0;
    std::uint32_t index_width_bits = 0;
    std::uint32_t matrix_width = 0;
    std::uint32_t matrix_height = 0;
    std::uint64_t matrix_bit_count = 0;
    std::uint64_t matrix_byte_count = 0;
    std::string matrix_sha256;
};

struct FlagSet {
    bool warp_face = false;
    bool weft_face = false;
    bool reinforced_edge = false;
    bool has_tie_up = false;
    bool has_extension = false;
    bool local_index_override = false;
    std::uint8_t padding_bits = 0;
};

struct ExtensionInfo {
    bool present = false;
    std::uint16_t tag = 0;
    std::uint8_t type = 0;
    std::uint32_t declared_length = 0;
    std::uint32_t actual_length = 0;
    bool length_mismatch = false;
    std::string payload_sha256;
};

struct BitFaultRecord {
    std::string category;
    std::string segment_id;
    int bit_offset = -1;
    std::uint64_t canonical_bit_offset = 0;
    int ecc_block = -1;
    int wire_block_bit_offset = -1;
    std::uint64_t wire_frame_bit_offset = 0;
    int syndrome = 0;
    bool corrected = true;
};

struct FrameAccount {
    std::uint32_t sequence = 0;
    std::uint32_t frame_id = 0;
    std::uint64_t start_offset = 0;
    std::uint64_t end_offset_exclusive = 0;
    std::uint64_t byte_length = 0;

    OrganizationFields organization;
    FlagSet flags;
    std::uint8_t context_mode = CONTEXT_GLOBAL;
    std::string context_source = "global";
    std::string context_id;
    std::string palette_sha256;
    std::uint32_t local_palette_count = 0;
    std::vector<std::uint32_t> local_palette;

    std::uint32_t index_count = 0;
    std::vector<std::uint32_t> indices;
    std::string indices_sha256;
    std::vector<std::string> resolved_colors;
    std::string resolved_sha256;

    ExtensionInfo extension;
    std::vector<BitFaultRecord> bit_errors;
    std::vector<std::string> anomalies;

    std::uint64_t resync_start_byte = 0;
    bool recoverable = true;
    bool needs_reexport = false;
    std::string status = "ok";
    std::string content_hash;
};

struct DirectoryEntry {
    std::uint32_t frame_id = 0;
    std::uint32_t sequence = 0;
    std::uint64_t start_offset = 0;
    std::uint64_t wire_length = 0;
    std::uint32_t anomaly_flags = 0;
};

struct BatchInfo {
    std::uint64_t seed = 0;
    std::uint32_t frame_count = 0;
    std::uint16_t palette_count = 0;
    std::uint32_t header_block_length = 0;
    std::uint64_t directory_offset = 0;
    std::uint32_t directory_length = 0;
    Bytes global_palette;
    std::string global_palette_sha256;
    std::vector<DirectoryEntry> directory;
};

struct ResyncEvent {
    std::uint32_t segment_index = 0;
    std::uint64_t gap_start_byte = 0;
    std::uint64_t boundary_offset = 0;
    std::uint64_t boundary_end_offset = 0;
    std::uint32_t boundary_sequence = 0;
    std::uint32_t boundary_frame_id = 0;
};

struct DamageSegmentTruth {
    std::uint32_t index = 0;
    std::uint64_t start_byte = 0;
    std::uint64_t end_byte_exclusive = 0;
    std::vector<std::uint32_t> affected_sequences;
    bool has_expected_boundary = false;
    std::uint64_t expected_boundary_offset = 0;
};

struct TruthManifest {
    std::uint64_t seed = 0;
    std::string profile;
    std::uint32_t frame_count = 0;
    std::uint32_t header_block_length = 0;
    std::string global_palette_sha256;
    std::vector<std::uint32_t> global_palette;
    std::vector<FrameAccount> frames;
    std::vector<DamageSegmentTruth> damage_segments;
};

struct DecodeSummary {
    std::uint64_t file_bytes = 0;
    std::uint32_t frame_count = 0;
    std::uint32_t recovered_frames = 0;
    std::uint32_t unrecoverable_frames = 0;
    std::uint32_t bit_corrected_frames = 0;
    std::uint32_t extension_mismatch_frames = 0;
    std::vector<ResyncEvent> resync_events;
    std::uint64_t elapsed_ns = 0;
    long peak_rss_kb = 0;
};

struct DecodeOptions {
    bool verify_crc = true;
};

inline std::string contextSourceName(std::uint8_t mode) {
    switch (mode) {
        case CONTEXT_LOCAL_REDEFINE: return "local";
        case CONTEXT_RESTORE_GLOBAL: return "global_restored";
        case CONTEXT_GLOBAL:
        default: return "global";
    }
}

inline std::string colorHex(std::uint32_t rgba) {
    char buffer[8];
    std::snprintf(buffer, sizeof(buffer), "#%02X%02X%02X",
                  static_cast<unsigned>((rgba >> 24) & 0xffU),
                  static_cast<unsigned>((rgba >> 16) & 0xffU),
                  static_cast<unsigned>((rgba >> 8) & 0xffU));
    return std::string(buffer);
}

}  // namespace gsb
