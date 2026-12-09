#include "tilecheck/contract.hpp"
#include "tilecheck/crc32.hpp"
#include "tilecheck/json.hpp"

#include <algorithm>
#include <array>
#include <cstdint>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <iterator>
#include <sstream>
#include <stdexcept>
#include <string>
#include <vector>

namespace {

namespace fs = std::filesystem;
using tilecheck::Crc32Ieee;
using tilecheck::kFixedHeaderSize;
using tilecheck::kFormatVersion;
using tilecheck::kMagic;
using tilecheck::kMaximumEntryPayload;
using tilecheck::kMaximumEntryCount;
using tilecheck::kMinimumEntryPayload;
using tilecheck::kMinimumEntryCount;
using tilecheck::kTailSize;
using tilecheck::json_string;

struct BaselineItem {
    std::string block_id;
    std::string path;
};

struct BaselineResult {
    std::string block_id;
    std::string verdict = "truncated";
    bool has_location = false;
    uint64_t offset = 0;
    int64_t record_index = -1;
    std::string segment = "none";
    uint32_t declared_count = 0;
    uint32_t checked_count = 0;
    uint32_t stored_checksum = 0;
    uint32_t computed_checksum = 0;
};

uint16_t u16le(const std::vector<uint8_t>& data, std::size_t offset) {
    return static_cast<uint16_t>(data[offset] | (data[offset + 1] << 8));
}

uint32_t u32le(const std::vector<uint8_t>& data, std::size_t offset) {
    return static_cast<uint32_t>(data[offset]) |
           (static_cast<uint32_t>(data[offset + 1]) << 8) |
           (static_cast<uint32_t>(data[offset + 2]) << 16) |
           (static_cast<uint32_t>(data[offset + 3]) << 24);
}

std::string extract_string(const std::string& line, const std::string& key) {
    const std::string pattern = "\"" + key + "\"";
    const std::size_t key_at = line.find(pattern);
    if (key_at == std::string::npos) {
        return {};
    }
    const std::size_t colon = line.find(':', key_at + pattern.size());
    if (colon == std::string::npos) {
        return {};
    }
    const std::size_t quote = line.find('"', colon + 1);
    if (quote == std::string::npos) {
        return {};
    }
    const std::size_t end = line.find('"', quote + 1);
    if (end == std::string::npos) {
        return {};
    }
    return line.substr(quote + 1, end - quote - 1);
}

std::vector<BaselineItem> read_manifest(const std::string& manifest, const std::string& root) {
    std::ifstream input(manifest, std::ios::binary);
    if (!input) {
        throw std::runtime_error("cannot open baseline manifest: " + manifest);
    }
    std::vector<BaselineItem> items;
    std::string line;
    while (std::getline(input, line)) {
        if (!line.empty() && line.back() == '\r') {
            line.pop_back();
        }
        if (line.empty() || line.find_first_not_of(" \t") == std::string::npos ||
            line[line.find_first_not_of(" \t")] == '#') {
            continue;
        }
        BaselineItem item;
        item.block_id = extract_string(line, "block_id");
        item.path = extract_string(line, "path");
        if (item.block_id.empty() || item.path.empty()) {
            throw std::runtime_error("baseline manifest requires block_id and path");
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

BaselineResult validate_whole_block(const BaselineItem& item) {
    BaselineResult result;
    result.block_id = item.block_id;
    std::ifstream input(item.path, std::ios::binary);
    if (!input) {
        result.verdict = "io_error";
        return result;
    }
    std::vector<uint8_t> data((std::istreambuf_iterator<char>(input)),
                              std::istreambuf_iterator<char>());
    const uint64_t size = data.size();

    if (size < kFixedHeaderSize) {
        result.verdict = "truncated";
        result.has_location = true;
        result.offset = size;
        result.record_index = 0;
        result.segment = "header";
        return result;
    }

    if (!std::equal(std::begin(kMagic), std::end(kMagic), data.begin())) {
        result.verdict = "adaptation_incompatible";
        result.has_location = true;
        result.offset = 0;
        result.record_index = 0;
        result.segment = "header";
        return result;
    }
    if (u16le(data, 8) != kFormatVersion) {
        result.verdict = "adaptation_incompatible";
        result.has_location = true;
        result.offset = 8;
        result.record_index = 0;
        result.segment = "header";
        return result;
    }

    const uint32_t header_length = u16le(data, 10);
    const uint32_t entry_count = u32le(data, 32);
    const uint32_t entry_offset = u32le(data, 36);
    const uint32_t algorithm = u32le(data, 40);
    result.declared_count = entry_count;

    if (header_length < kFixedHeaderSize || header_length % 4 != 0 ||
        entry_offset != header_length || entry_count < kMinimumEntryCount ||
        entry_count > kMaximumEntryCount || algorithm != tilecheck::kCrc32IeeeAlgorithm ||
        header_length > size) {
        result.verdict = "adaptation_incompatible";
        result.has_location = true;
        result.record_index = 0;
        result.segment = "header";
        if (header_length < kFixedHeaderSize || header_length % 4 != 0) {
            result.offset = 10;
        } else if (entry_count < kMinimumEntryCount || entry_count > kMaximumEntryCount) {
            result.offset = 32;
        } else if (entry_offset != header_length) {
            result.offset = 36;
        } else {
            result.offset = 40;
        }
        return result;
    }

    std::size_t position = header_length;
    uint32_t checked = 0;
    for (uint32_t record_index = 1; record_index <= entry_count; ++record_index) {
        if (position + 4 > size) {
            result.verdict = "truncated";
            result.has_location = true;
            result.offset = size;
            result.record_index = record_index;
            result.segment = "length_prefix";
            return result;
        }
        const uint64_t prefix_offset = position;
        const uint32_t entry_length = u32le(data, position);
        position += 4;
        if (entry_length < kMinimumEntryPayload || entry_length > kMaximumEntryPayload) {
            result.verdict = "entry_length_out_of_range";
            result.has_location = true;
            result.offset = prefix_offset;
            result.record_index = record_index;
            result.segment = "length_prefix";
            return result;
        }
        if (static_cast<uint64_t>(position) + entry_length > size) {
            result.verdict = "truncated";
            result.has_location = true;
            result.offset = size;
            result.record_index = record_index;
            result.segment = "record_payload";
            return result;
        }
        position += entry_length;
        ++checked;
    }
    result.checked_count = checked;

    if (position + kTailSize > size) {
        result.verdict = "truncated";
        result.has_location = true;
        result.offset = size;
        result.record_index = 0;
        result.segment = "tail_checksum";
        return result;
    }
    if (position + kTailSize < size) {
        result.verdict = "adaptation_incompatible";
        result.has_location = true;
        result.offset = position;
        result.record_index = 0;
        result.segment = "eof";
        return result;
    }

    const uint32_t stored = u32le(data, size - kTailSize);
    Crc32Ieee crc;
    crc.update(data.data(), static_cast<std::size_t>(size - kTailSize));
    const uint32_t computed = crc.value();
    result.stored_checksum = stored;
    result.computed_checksum = computed;
    if (stored != computed) {
        result.verdict = "checksum_mismatch";
        result.has_location = true;
        result.offset = size - kTailSize;
        result.record_index = 0;
        result.segment = "tail_checksum";
        return result;
    }
    result.verdict = "ok";
    return result;
}

std::string result_json(const BaselineResult& result) {
    std::ostringstream out;
    out << '{'
        << "\"block_id\":" << json_string(result.block_id) << ','
        << "\"verdict\":" << json_string(result.verdict) << ',';
    if (result.has_location) {
        out << "\"error_offset\":" << result.offset << ','
            << "\"error_record_index\":" << result.record_index << ','
            << "\"segment\":" << json_string(result.segment) << ',';
    } else {
        out << "\"error_offset\":null,"
            << "\"error_record_index\":null,"
            << "\"segment\":null,";
    }
    out << "\"declared_entry_count\":" << result.declared_count << ','
        << "\"checked_entry_count\":" << result.checked_count << ','
        << "\"stored_checksum\":" << result.stored_checksum << ','
        << "\"computed_checksum\":" << result.computed_checksum << "}\n";
    return out.str();
}

}  // namespace

int main(int argc, char** argv) {
    std::string manifest;
    std::string root = ".";
    std::string accounts;
    for (int i = 1; i < argc; ++i) {
        const std::string argument = argv[i];
        if (argument == "--manifest" && i + 1 < argc) {
            manifest = argv[++i];
        } else if (argument.rfind("--manifest=", 0) == 0) {
            manifest = argument.substr(11);
        } else if (argument == "--root" && i + 1 < argc) {
            root = argv[++i];
        } else if (argument.rfind("--root=", 0) == 0) {
            root = argument.substr(7);
        } else if (argument == "--accounts" && i + 1 < argc) {
            accounts = argv[++i];
        } else if (argument.rfind("--accounts=", 0) == 0) {
            accounts = argument.substr(11);
        } else {
            std::cerr << "tilecheck-baseline: unknown or incomplete argument: " << argument << '\n';
            return 2;
        }
    }
    if (manifest.empty()) {
        std::cerr << "usage: tilecheck-baseline --manifest FILE [--root DIR] [--accounts FILE]\n";
        return 2;
    }
    try {
        const std::vector<BaselineItem> items = read_manifest(manifest, root);
        std::ofstream output;
        if (!accounts.empty()) {
            fs::path path(accounts);
            if (path.has_parent_path()) {
                fs::create_directories(path.parent_path());
            }
            output.open(accounts, std::ios::binary | std::ios::trunc);
            if (!output) {
                throw std::runtime_error("cannot write baseline accounts: " + accounts);
            }
        }
        for (const BaselineItem& item : items) {
            const BaselineResult result = validate_whole_block(item);
            if (output) {
                output << result_json(result);
            }
        }
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "tilecheck-baseline: " << error.what() << '\n';
        return 2;
    }
}
