#include "tilecheck/contract.hpp"

#include "tilecheck/crc32.hpp"
#include "tilecheck/json.hpp"

#include <algorithm>
#include <array>
#include <atomic>
#include <chrono>
#include <ctime>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <sstream>
#include <stdexcept>
#include <string>
#include <thread>
#include <vector>

namespace tilecheck {

const char* verdict_name(Verdict verdict) {
    switch (verdict) {
        case Verdict::Ok:
            return "ok";
        case Verdict::ChecksumMismatch:
            return "checksum_mismatch";
        case Verdict::EntryLengthOutOfRange:
            return "entry_length_out_of_range";
        case Verdict::Truncated:
            return "truncated";
        case Verdict::AdaptationIncompatible:
            return "adaptation_incompatible";
        case Verdict::IoError:
            return "io_error";
    }
    return "unknown";
}

const char* segment_name(Segment segment) {
    switch (segment) {
        case Segment::None:
            return "none";
        case Segment::Header:
            return "header";
        case Segment::HeaderPadding:
            return "header_padding";
        case Segment::LengthPrefix:
            return "length_prefix";
        case Segment::RecordPayload:
            return "record_payload";
        case Segment::TailChecksum:
            return "tail_checksum";
        case Segment::Eof:
            return "eof";
    }
    return "unknown";
}

std::string result_to_json(const BlockResult& result) {
    std::ostringstream out;
    out << '{';
    out << "\"block_id\":" << json_string(result.block_id) << ',';
    out << "\"path\":" << json_string(result.path) << ',';
    out << "\"cycle_id\":" << json_string(result.cycle_id) << ',';
    out << "\"file_size\":" << result.file_size << ',';
    out << "\"verdict\":" << json_string(verdict_name(result.verdict)) << ',';
    out << "\"adaptation_state\":";
    if (result.verdict == Verdict::AdaptationIncompatible) {
        out << json_string("rejected");
    } else if (result.adaptation.reasons.empty()) {
        out << json_string("compatible");
    } else {
        out << json_string("inconsistent");
    }
    out << ',';
    if (result.has_error_location) {
        out << "\"error_offset\":" << result.error_offset << ',';
        out << "\"error_record_index\":" << result.error_record_index << ',';
        out << "\"segment\":" << json_string(segment_name(result.segment)) << ',';
    } else {
        out << "\"error_offset\":null,";
        out << "\"error_record_index\":null,";
        out << "\"segment\":null,";
    }
    out << "\"declared_entry_count\":" << result.declared_entry_count << ',';
    out << "\"checked_entry_count\":" << result.checked_entry_count << ',';
    out << "\"stored_checksum\":" << result.stored_checksum << ',';
    out << "\"computed_checksum\":" << result.computed_checksum << ',';
    out << "\"message\":" << json_string(result.message) << ',';

    const AdaptationInfo& adaptation = result.adaptation;
    out << "\"adaptation\":{";
    out << "\"magic_ok\":" << (adaptation.magic_ok ? "true" : "false") << ',';
    out << "\"version_ok\":" << (adaptation.version_ok ? "true" : "false") << ',';
    out << "\"header_len_present\":" << (adaptation.header_len_present ? "true" : "false") << ',';
    out << "\"header_len_declared\":" << adaptation.header_len_declared << ',';
    out << "\"entry_offset_declared\":" << adaptation.entry_offset_declared << ',';
    out << "\"entry_count_declared\":" << adaptation.entry_count_declared << ',';
    out << "\"checksum_algorithm\":" << adaptation.checksum_algorithm << ',';
    out << "\"file_size\":" << adaptation.file_size << ',';
    out << "\"fixed_header_available\":" << (adaptation.fixed_header_available ? "true" : "false") << ',';
    out << "\"header_len_at_least_fixed\":" << (adaptation.header_len_at_least_fixed ? "true" : "false") << ',';
    out << "\"header_len_four_byte_aligned\":" << (adaptation.header_len_four_byte_aligned ? "true" : "false") << ',';
    out << "\"entry_offset_matches_header_len\":"
        << (adaptation.entry_offset_matches_header_len ? "true" : "false") << ',';
    out << "\"entry_count_in_envelope\":" << (adaptation.entry_count_in_envelope ? "true" : "false") << ',';
    out << "\"checksum_available\":" << (adaptation.checksum_available ? "true" : "false") << ',';
    out << "\"stored_checksum\":" << adaptation.stored_checksum << ',';
    out << "\"computed_checksum\":" << adaptation.computed_checksum << ',';
    out << "\"checksum_match\":" << (adaptation.checksum_match ? "true" : "false") << ',';
    out << "\"reasons\":[";
    for (std::size_t i = 0; i < adaptation.reasons.size(); ++i) {
        if (i != 0) {
            out << ',';
        }
        out << json_string(adaptation.reasons[i]);
    }
    out << "]}}";
    return out.str();
}

namespace {

namespace fs = std::filesystem;

struct ManifestItem {
    std::string block_id;
    std::string path;
    std::string cycle_id;
};

struct BatchOptions {
    std::string manifest;
    std::string directory;
    std::string root = ".";
    std::string accounts;
    std::string run_log;
    std::string batch_id;
    unsigned jobs = 0;
};

uint16_t load_u16_le(const uint8_t* data) {
    return static_cast<uint16_t>(data[0] | (static_cast<uint16_t>(data[1]) << 8));
}

uint32_t load_u32_le(const uint8_t* data) {
    return static_cast<uint32_t>(data[0]) |
           (static_cast<uint32_t>(data[1]) << 8) |
           (static_cast<uint32_t>(data[2]) << 16) |
           (static_cast<uint32_t>(data[3]) << 24);
}

std::size_t read_some(std::ifstream& input, uint8_t* destination, std::size_t length) {
    input.read(reinterpret_cast<char*>(destination), static_cast<std::streamsize>(length));
    return static_cast<std::size_t>(input.gcount());
}

void add_reason(AdaptationInfo& adaptation, const std::string& reason) {
    if (std::find(adaptation.reasons.begin(), adaptation.reasons.end(), reason) ==
        adaptation.reasons.end()) {
        adaptation.reasons.push_back(reason);
    }
}

BlockResult& mark_truncated(BlockResult& result, uint64_t file_size, uint64_t offset,
                           int64_t record_index, Segment segment, const std::string& message,
                           const std::string& reason) {
    result.file_size = file_size;
    result.adaptation.file_size = file_size;
    result.verdict = Verdict::Truncated;
    result.segment = segment;
    result.has_error_location = true;
    result.error_offset = offset;
    result.error_record_index = record_index;
    result.message = message;
    add_reason(result.adaptation, reason);
    return result;
}

BlockResult validate_block_file(const ManifestItem& item) {
    BlockResult result;
    result.block_id = item.block_id;
    result.path = item.path;
    result.cycle_id = item.cycle_id;

    std::ifstream input(item.path, std::ios::binary);
    if (!input) {
        result.verdict = Verdict::IoError;
        result.message = "cannot open block file: " + item.path;
        std::error_code error;
        result.file_size = static_cast<uint64_t>(fs::file_size(item.path, error));
        result.adaptation.file_size = result.file_size;
        return result;
    }

    input.seekg(0, std::ios::end);
    const std::streamoff end_position = input.tellg();
    if (end_position < 0) {
        result.verdict = Verdict::IoError;
        result.message = "cannot determine block size: " + item.path;
        return result;
    }
    const uint64_t file_size = static_cast<uint64_t>(end_position);
    input.seekg(0, std::ios::beg);
    result.file_size = file_size;
    result.adaptation.file_size = file_size;

    std::array<uint8_t, kFixedHeaderSize> header{};
    const std::size_t header_read = read_some(input, header.data(), header.size());
    if (header_read < kFixedHeaderSize) {
        if (header_read >= 8) {
            result.adaptation.magic_ok =
                std::equal(std::begin(kMagic), std::end(kMagic), header.begin());
        }
        if (header_read >= 12) {
            result.adaptation.header_len_present = true;
            result.adaptation.header_len_declared = load_u16_le(header.data() + 10);
        }
        if (header_read >= 36) {
            result.adaptation.entry_count_declared = load_u32_le(header.data() + 32);
        }
        if (header_read >= 40) {
            result.adaptation.entry_offset_declared = load_u32_le(header.data() + 36);
        }
        if (header_read >= 44) {
            result.adaptation.checksum_algorithm = load_u32_le(header.data() + 40);
        }
        return mark_truncated(
            result, file_size, file_size, 0, Segment::Header,
            "header truncated: expected 64 bytes, observed " + std::to_string(header_read),
            "HEADER_TRUNCATED");
    }

    Crc32Ieee crc;
    crc.update(header.data(), header.size());

    AdaptationInfo& adaptation = result.adaptation;
    adaptation.fixed_header_available = true;
    adaptation.magic_ok = std::equal(std::begin(kMagic), std::end(kMagic), header.begin());
    adaptation.version_ok = load_u16_le(header.data() + 8) == kFormatVersion;
    adaptation.header_len_present = true;
    adaptation.header_len_declared = load_u16_le(header.data() + 10);
    adaptation.entry_count_declared = load_u32_le(header.data() + 32);
    adaptation.entry_offset_declared = load_u32_le(header.data() + 36);
    adaptation.checksum_algorithm = load_u32_le(header.data() + 40);

    const uint32_t header_length = adaptation.header_len_declared;
    const uint32_t entry_count = adaptation.entry_count_declared;
    result.declared_entry_count = entry_count;
    adaptation.header_len_at_least_fixed = header_length >= kMinimumHeaderLength;
    adaptation.header_len_four_byte_aligned = header_length % 4 == 0;
    adaptation.entry_offset_matches_header_len =
        adaptation.entry_offset_declared == header_length;
    adaptation.entry_count_in_envelope =
        entry_count >= kMinimumEntryCount && entry_count <= kMaximumEntryCount;
    const bool algorithm_supported =
        adaptation.checksum_algorithm == kCrc32IeeeAlgorithm;

    if (!adaptation.magic_ok) {
        add_reason(adaptation, "BAD_MAGIC");
    }
    if (!adaptation.version_ok) {
        add_reason(adaptation, "UNSUPPORTED_FORMAT_VERSION");
    }
    if (!adaptation.header_len_at_least_fixed) {
        add_reason(adaptation, "HEADER_LEN_BELOW_FIXED");
    }
    if (!adaptation.header_len_four_byte_aligned) {
        add_reason(adaptation, "HEADER_LEN_NOT_FOUR_BYTE_ALIGNED");
    }
    if (!adaptation.entry_count_in_envelope) {
        add_reason(adaptation, "ENTRY_COUNT_OUT_OF_ENVELOPE");
    }
    if (!adaptation.entry_offset_matches_header_len) {
        add_reason(adaptation, "ENTRY_OFFSET_MISMATCH");
    }
    if (!algorithm_supported) {
        add_reason(adaptation, "UNSUPPORTED_CHECKSUM_ALGORITHM");
    }

    const bool adaptation_rejected =
        !adaptation.magic_ok || !adaptation.version_ok ||
        !adaptation.header_len_at_least_fixed ||
        !adaptation.header_len_four_byte_aligned ||
        !adaptation.entry_count_in_envelope ||
        !adaptation.entry_offset_matches_header_len || !algorithm_supported;
    if (adaptation_rejected) {
        result.verdict = Verdict::AdaptationIncompatible;
        result.segment = Segment::Header;
        result.has_error_location = true;
        result.error_record_index = 0;
        if (!adaptation.magic_ok) {
            result.error_offset = 0;
        } else if (!adaptation.version_ok) {
            result.error_offset = 8;
        } else if (!adaptation.header_len_at_least_fixed ||
                   !adaptation.header_len_four_byte_aligned) {
            result.error_offset = 10;
        } else if (!adaptation.entry_count_in_envelope) {
            result.error_offset = 32;
        } else if (!adaptation.entry_offset_matches_header_len) {
            result.error_offset = 36;
        } else {
            result.error_offset = 40;
        }
        std::ostringstream message;
        message << "format adaptation rejected at header offset " << result.error_offset
                << ": " << adaptation.reasons.front();
        result.message = message.str();
        return result;
    }

    uint64_t position = kFixedHeaderSize;
    uint64_t header_padding = static_cast<uint64_t>(header_length) - kFixedHeaderSize;
    std::array<uint8_t, 4096> chunk{};
    while (header_padding > 0) {
        const std::size_t wanted =
            static_cast<std::size_t>(std::min<uint64_t>(header_padding, chunk.size()));
        const std::size_t read = read_some(input, chunk.data(), wanted);
        crc.update(chunk.data(), read);
        position += read;
        header_padding -= read;
        if (read < wanted) {
            return mark_truncated(
                result, file_size, file_size, 0, Segment::HeaderPadding,
                "header padding truncated at EOF while reaching header_len " +
                    std::to_string(header_length),
                "HEADER_PADDING_TRUNCATED");
        }
    }

    uint32_t checked_entries = 0;
    for (uint32_t record_index = 1; record_index <= entry_count; ++record_index) {
        const uint64_t length_prefix_offset = position;
        std::array<uint8_t, 4> length_bytes{};
        const std::size_t length_read = read_some(input, length_bytes.data(), 4);
        if (length_read < 4) {
            result.checked_entry_count = checked_entries;
            return mark_truncated(
                result, file_size, file_size, static_cast<int64_t>(record_index),
                Segment::LengthPrefix,
                "record " + std::to_string(record_index) +
                    " length prefix is truncated at EOF",
                "LENGTH_PREFIX_TRUNCATED");
        }
        crc.update(length_bytes.data(), length_bytes.size());
        const uint32_t entry_length = load_u32_le(length_bytes.data());
        position += 4;

        if (entry_length < kMinimumEntryPayload ||
            entry_length > kMaximumEntryPayload) {
            result.checked_entry_count = checked_entries;
            result.verdict = Verdict::EntryLengthOutOfRange;
            result.segment = Segment::LengthPrefix;
            result.has_error_location = true;
            result.error_offset = length_prefix_offset;
            result.error_record_index = static_cast<int64_t>(record_index);
            result.message =
                "record " + std::to_string(record_index) + " length " +
                std::to_string(entry_length) + " is outside [" +
                std::to_string(kMinimumEntryPayload) + ", " +
                std::to_string(kMaximumEntryPayload) + "] at offset " +
                std::to_string(length_prefix_offset);
            add_reason(adaptation, "ENTRY_LENGTH_OUT_OF_RANGE");
            return result;
        }

        uint64_t payload_remaining = entry_length;
        while (payload_remaining > 0) {
            const std::size_t wanted = static_cast<std::size_t>(
                std::min<uint64_t>(payload_remaining, chunk.size()));
            const std::size_t payload_read = read_some(input, chunk.data(), wanted);
            if (payload_read == 0) {
                result.checked_entry_count = checked_entries;
                return mark_truncated(
                    result, file_size, file_size, static_cast<int64_t>(record_index),
                    Segment::RecordPayload,
                    "record " + std::to_string(record_index) +
                        " payload is truncated at EOF",
                    "RECORD_PAYLOAD_TRUNCATED");
            }
            crc.update(chunk.data(), payload_read);
            position += payload_read;
            payload_remaining -= payload_read;
            if (payload_read < wanted) {
                result.checked_entry_count = checked_entries;
                return mark_truncated(
                    result, file_size, file_size, static_cast<int64_t>(record_index),
                    Segment::RecordPayload,
                    "record " + std::to_string(record_index) +
                        " payload is truncated at EOF",
                    "RECORD_PAYLOAD_TRUNCATED");
            }
        }
        ++checked_entries;
    }

    result.checked_entry_count = checked_entries;
    const uint64_t tail_offset = position;
    if (tail_offset + kTailSize > file_size) {
        return mark_truncated(
            result, file_size, file_size, 0, Segment::TailChecksum,
            "tail checksum is truncated after " + std::to_string(checked_entries) +
                " complete records",
            "TAIL_CHECKSUM_TRUNCATED");
    }
    if (tail_offset + kTailSize < file_size) {
        result.verdict = Verdict::AdaptationIncompatible;
        result.segment = Segment::Eof;
        result.has_error_location = true;
        result.error_offset = tail_offset;
        result.error_record_index = 0;
        result.message = "unexpected bytes remain before the final four-byte tail checksum";
        add_reason(adaptation, "UNEXPECTED_BYTES_BEFORE_TAIL");
        return result;
    }

    std::array<uint8_t, kTailSize> tail_bytes{};
    const std::size_t tail_read = read_some(input, tail_bytes.data(), tail_bytes.size());
    if (tail_read < kTailSize) {
        return mark_truncated(
            result, file_size, file_size, 0, Segment::TailChecksum,
            "tail checksum read is incomplete", "TAIL_CHECKSUM_TRUNCATED");
    }

    const uint32_t stored_checksum = load_u32_le(tail_bytes.data());
    const uint32_t computed_checksum = crc.value();
    result.stored_checksum = stored_checksum;
    result.computed_checksum = computed_checksum;
    adaptation.checksum_available = true;
    adaptation.stored_checksum = stored_checksum;
    adaptation.computed_checksum = computed_checksum;
    adaptation.checksum_match = stored_checksum == computed_checksum;

    if (stored_checksum != computed_checksum) {
        result.verdict = Verdict::ChecksumMismatch;
        result.segment = Segment::TailChecksum;
        result.has_error_location = true;
        result.error_offset = tail_offset;
        result.error_record_index = 0;
        std::ostringstream message;
        message << "tail CRC32 mismatch at offset " << tail_offset
                << ": stored=0x" << std::hex << stored_checksum
                << " computed=0x" << computed_checksum << std::dec;
        result.message = message.str();
        add_reason(adaptation, "TAIL_CHECKSUM_MISMATCH");
        return result;
    }

    result.verdict = Verdict::Ok;
    result.message = "block structure and tail CRC32 are valid";
    return result;
}

std::string extract_json_string(const std::string& line, const std::string& key) {
    const std::string key_pattern = "\"" + key + "\"";
    const std::size_t key_position = line.find(key_pattern);
    if (key_position == std::string::npos) {
        return {};
    }
    const std::size_t colon_position = line.find(':', key_position + key_pattern.size());
    if (colon_position == std::string::npos) {
        return {};
    }
    const std::size_t quote_position = line.find('"', colon_position + 1);
    if (quote_position == std::string::npos) {
        return {};
    }
    std::string value;
    for (std::size_t i = quote_position + 1; i < line.size(); ++i) {
        const char ch = line[i];
        if (ch == '\\' && i + 1 < line.size()) {
            const char escaped = line[++i];
            switch (escaped) {
                case '"':
                    value.push_back('"');
                    break;
                case '\\':
                    value.push_back('\\');
                    break;
                case '/':
                    value.push_back('/');
                    break;
                case 'b':
                    value.push_back('\b');
                    break;
                case 'f':
                    value.push_back('\f');
                    break;
                case 'n':
                    value.push_back('\n');
                    break;
                case 'r':
                    value.push_back('\r');
                    break;
                case 't':
                    value.push_back('\t');
                    break;
                default:
                    value.push_back(escaped);
                    break;
            }
        } else if (ch == '"') {
            return value;
        } else {
            value.push_back(ch);
        }
    }
    return {};
}

std::vector<ManifestItem> read_manifest(const std::string& manifest_path, const std::string& root) {
    std::ifstream manifest(manifest_path, std::ios::binary);
    if (!manifest) {
        throw std::runtime_error("cannot open manifest: " + manifest_path);
    }
    std::vector<ManifestItem> items;
    std::string line;
    while (std::getline(manifest, line)) {
        if (!line.empty() && line.back() == '\r') {
            line.pop_back();
        }
        const std::size_t first_non_space = line.find_first_not_of(" \t");
        if (line.empty() || first_non_space == std::string::npos || line[first_non_space] == '#') {
            continue;
        }
        ManifestItem item;
        item.block_id = extract_json_string(line, "block_id");
        item.path = extract_json_string(line, "path");
        item.cycle_id = extract_json_string(line, "cycle_id");
        if (item.block_id.empty() || item.path.empty()) {
            throw std::runtime_error("manifest line requires block_id and path: " + line);
        }
        fs::path path(item.path);
        if (path.is_relative()) {
            path = fs::path(root) / path;
        }
        item.path = path.lexically_normal().string();
        items.push_back(std::move(item));
    }
    return items;
}

std::vector<ManifestItem> read_directory(const std::string& directory, const std::string& root) {
    fs::path directory_path = directory;
    if (directory_path.is_relative()) {
        directory_path = fs::path(root) / directory_path;
    }
    std::vector<ManifestItem> items;
    std::error_code error;
    for (const fs::directory_entry& entry : fs::directory_iterator(directory_path, error)) {
        if (error) {
            throw std::runtime_error("cannot read directory: " + directory_path.string());
        }
        if (entry.is_regular_file() && entry.path().extension() == ".blk") {
            ManifestItem item;
            item.block_id = entry.path().stem().string();
            item.path = entry.path().string();
            item.cycle_id = entry.path().parent_path().filename().string();
            items.push_back(std::move(item));
        }
    }
    std::sort(items.begin(), items.end(), [](const ManifestItem& left, const ManifestItem& right) {
        return left.block_id < right.block_id;
    });
    return items;
}

void write_accounts(const std::string& accounts_path, const std::vector<BlockResult>& results) {
    if (accounts_path.empty()) {
        return;
    }
    fs::path output_path(accounts_path);
    if (output_path.has_parent_path()) {
        fs::create_directories(output_path.parent_path());
    }
    std::ofstream output(accounts_path, std::ios::binary | std::ios::trunc);
    if (!output) {
        throw std::runtime_error("cannot write accounts: " + accounts_path);
    }
    for (const BlockResult& result : results) {
        output << result_to_json(result) << '\n';
    }
    if (!output) {
        throw std::runtime_error("failed writing accounts: " + accounts_path);
    }
}

uint64_t read_peak_rss_kb() {
    std::ifstream status("/proc/self/status");
    if (!status) {
        return 0;
    }
    std::string line;
    while (std::getline(status, line)) {
        if (line.rfind("VmHWM:", 0) == 0) {
            std::istringstream stream(line.substr(7));
            uint64_t value = 0;
            stream >> value;
            return value;
        }
    }
    return 0;
}

std::string current_utc_timestamp() {
    const auto now = std::chrono::system_clock::now();
    const std::time_t value = std::chrono::system_clock::to_time_t(now);
    std::tm tm_value{};
    gmtime_r(&value, &tm_value);
    char buffer[32];
    if (std::strftime(buffer, sizeof(buffer), "%Y-%m-%dT%H:%M:%SZ", &tm_value) == 0) {
        return "unknown";
    }
    return buffer;
}

void append_run_observation(const BatchOptions& options, const std::vector<BlockResult>& results,
                           double elapsed_ms, unsigned jobs) {
    if (options.run_log.empty()) {
        return;
    }
    fs::path log_path(options.run_log);
    if (log_path.has_parent_path()) {
        fs::create_directories(log_path.parent_path());
    }
    std::ofstream log(options.run_log, std::ios::binary | std::ios::app);
    if (!log) {
        throw std::runtime_error("cannot append run log: " + options.run_log);
    }

    uint64_t declared_entries = 0;
    uint64_t checked_entries = 0;
    uint64_t total_bytes = 0;
    std::array<uint64_t, 6> verdict_counts{};
    uint64_t compatible = 0;
    uint64_t inconsistent = 0;
    uint64_t rejected = 0;
    for (const BlockResult& result : results) {
        declared_entries += result.declared_entry_count;
        checked_entries += result.checked_entry_count;
        total_bytes += result.file_size;
        verdict_counts[static_cast<std::size_t>(result.verdict)]++;
        if (result.verdict == Verdict::AdaptationIncompatible) {
            ++rejected;
        } else if (result.adaptation.reasons.empty()) {
            ++compatible;
        } else {
            ++inconsistent;
        }
    }

    log << '{'
        << "\"timestamp\":" << json_string(current_utc_timestamp()) << ','
        << "\"batch_id\":" << json_string(options.batch_id) << ','
        << "\"manifest\":" << json_string(options.manifest) << ','
        << "\"directory\":" << json_string(options.directory) << ','
        << "\"elapsed_ms\":" << elapsed_ms << ','
        << "\"jobs\":" << jobs << ','
        << "\"block_count\":" << results.size() << ','
        << "\"declared_entry_count\":" << declared_entries << ','
        << "\"checked_entry_count\":" << checked_entries << ','
        << "\"total_bytes\":" << total_bytes << ','
        << "\"peak_rss_kb\":" << read_peak_rss_kb() << ','
        << "\"verdict_counts\":{"
        << "\"ok\":" << verdict_counts[static_cast<std::size_t>(Verdict::Ok)] << ','
        << "\"checksum_mismatch\":"
        << verdict_counts[static_cast<std::size_t>(Verdict::ChecksumMismatch)] << ','
        << "\"entry_length_out_of_range\":"
        << verdict_counts[static_cast<std::size_t>(Verdict::EntryLengthOutOfRange)] << ','
        << "\"truncated\":" << verdict_counts[static_cast<std::size_t>(Verdict::Truncated)] << ','
        << "\"adaptation_incompatible\":"
        << verdict_counts[static_cast<std::size_t>(Verdict::AdaptationIncompatible)] << ','
        << "\"io_error\":" << verdict_counts[static_cast<std::size_t>(Verdict::IoError)]
        << "},"
        << "\"adaptation_counts\":{"
        << "\"compatible\":" << compatible << ','
        << "\"inconsistent\":" << inconsistent << ','
        << "\"rejected\":" << rejected
        << "}}\n";
    if (!log) {
        throw std::runtime_error("failed appending run log: " + options.run_log);
    }
}

unsigned parse_jobs(const std::string& value) {
    const int parsed = std::stoi(value);
    if (parsed < 1) {
        throw std::invalid_argument("jobs must be positive");
    }
    return static_cast<unsigned>(parsed);
}

void print_usage() {
    std::cerr << "Usage:\n"
              << "  tilecheck check --manifest FILE.jsonl --accounts FILE.jsonl [options]\n"
              << "  tilecheck adapt --manifest FILE.jsonl --output FILE.jsonl [options]\n"
              << "  tilecheck check --directory DIR --accounts FILE.jsonl\n"
              << "Options:\n"
              << "  --root DIR           Resolve relative manifest/directory paths (default: .)\n"
              << "  --jobs N             Worker threads (default: min(8, hardware concurrency))\n"
              << "  --run-log FILE       Append one fixed-size batch observation JSON object\n"
              << "  --batch-id ID        Batch identifier for run observations\n"
              << "  --output FILE        Alias for --accounts in adapt mode\n";
}

int run_batch(const BatchOptions& options) {
    std::vector<ManifestItem> items;
    if (!options.manifest.empty()) {
        items = read_manifest(options.manifest, options.root);
    } else if (!options.directory.empty()) {
        items = read_directory(options.directory, options.root);
    } else {
        throw std::invalid_argument("either --manifest or --directory is required");
    }
    if (items.empty()) {
        throw std::runtime_error("batch contains no record blocks");
    }

    unsigned hardware = std::thread::hardware_concurrency();
    if (hardware == 0) {
        hardware = 1;
    }
    unsigned jobs = options.jobs == 0 ? std::min<unsigned>(8, hardware) : options.jobs;
    jobs = std::max<unsigned>(1, std::min<unsigned>(jobs, static_cast<unsigned>(items.size())));

    std::vector<BlockResult> results(items.size());
    std::atomic<std::size_t> next_index{0};
    auto worker = [&]() {
        while (true) {
            const std::size_t index = next_index.fetch_add(1, std::memory_order_relaxed);
            if (index >= items.size()) {
                break;
            }
            results[index] = validate_block_file(items[index]);
        }
    };

    const auto start = std::chrono::steady_clock::now();
    std::vector<std::thread> workers;
    workers.reserve(jobs);
    for (unsigned i = 0; i < jobs; ++i) {
        workers.emplace_back(worker);
    }
    for (std::thread& worker_thread : workers) {
        worker_thread.join();
    }
    const auto finish = std::chrono::steady_clock::now();
    const double elapsed_ms =
        std::chrono::duration<double, std::milli>(finish - start).count();

    write_accounts(options.accounts, results);
    append_run_observation(options, results, elapsed_ms, jobs);

    uint64_t verdict_counts[6]{};
    uint64_t total_bytes = 0;
    for (const BlockResult& result : results) {
        verdict_counts[static_cast<std::size_t>(result.verdict)]++;
        total_bytes += result.file_size;
    }

    std::cout << '{'
              << "\"batch_id\":" << json_string(options.batch_id) << ','
              << "\"block_count\":" << results.size() << ','
              << "\"jobs\":" << jobs << ','
              << "\"elapsed_ms\":" << elapsed_ms << ','
              << "\"total_bytes\":" << total_bytes << ','
              << "\"verdict_counts\":{";
    for (std::size_t i = 0; i < 6; ++i) {
        if (i != 0) {
            std::cout << ',';
        }
        std::cout << json_string(verdict_name(static_cast<Verdict>(i))) << ':'
                  << verdict_counts[i];
    }
    std::cout << "}}\n";

    for (const BlockResult& result : results) {
        if (result.verdict == Verdict::IoError) {
            return 2;
        }
    }
    return 0;
}

}  // namespace

}  // namespace tilecheck

int main(int argc, char** argv) {
    using namespace tilecheck;
    if (argc < 2) {
        print_usage();
        return 2;
    }
    const std::string command = argv[1];
    if (command == "version" || command == "--version") {
        std::cout << "tilecheck 1.0.0\n";
        return 0;
    }
    if (command != "check" && command != "adapt") {
        std::cerr << "tilecheck: unknown command: " << command << '\n';
        print_usage();
        return 2;
    }

    BatchOptions options;
    options.batch_id = "batch";
    try {
        for (int i = 2; i < argc; ++i) {
            const std::string argument = argv[i];
            if (argument == "--manifest") {
                options.manifest = argv[++i];
            } else if (argument.rfind("--manifest=", 0) == 0) {
                options.manifest = argument.substr(11);
            } else if (argument == "--directory") {
                options.directory = argv[++i];
            } else if (argument.rfind("--directory=", 0) == 0) {
                options.directory = argument.substr(12);
            } else if (argument == "--root") {
                options.root = argv[++i];
            } else if (argument.rfind("--root=", 0) == 0) {
                options.root = argument.substr(7);
            } else if (argument == "--accounts") {
                options.accounts = argv[++i];
            } else if (argument.rfind("--accounts=", 0) == 0) {
                options.accounts = argument.substr(11);
            } else if (argument == "--output") {
                options.accounts = argv[++i];
            } else if (argument.rfind("--output=", 0) == 0) {
                options.accounts = argument.substr(9);
            } else if (argument == "--run-log") {
                options.run_log = argv[++i];
            } else if (argument.rfind("--run-log=", 0) == 0) {
                options.run_log = argument.substr(10);
            } else if (argument == "--batch-id") {
                options.batch_id = argv[++i];
            } else if (argument.rfind("--batch-id=", 0) == 0) {
                options.batch_id = argument.substr(11);
            } else if (argument == "--jobs") {
                options.jobs = parse_jobs(argv[++i]);
            } else if (argument.rfind("--jobs=", 0) == 0) {
                options.jobs = parse_jobs(argument.substr(7));
            } else if (!argument.empty() && argument[0] != '-') {
                if (options.manifest.empty()) {
                    options.manifest = argument;
                } else {
                    throw std::invalid_argument("unexpected positional argument: " + argument);
                }
            } else {
                throw std::invalid_argument("unknown option: " + argument);
            }
        }
        if (command == "adapt" && options.accounts.empty()) {
            throw std::invalid_argument("adapt requires --output");
        }
        return run_batch(options);
    } catch (const std::exception& error) {
        std::cerr << "tilecheck: " << error.what() << '\n';
        print_usage();
        return 2;
    }
}
