#pragma once

#include <fstream>
#include <stdexcept>
#include <string>

#include "gsb/BitStream.h"
#include "gsb/EccBlock.h"
#include "gsb/Model.h"
#include "gsb/Sha256.h"

namespace gsb {

inline std::uint64_t fileSize(const std::string& path) {
    std::ifstream input(path, std::ios::binary | std::ios::ate);
    if (!input) throw std::runtime_error("cannot open file: " + path);
    const std::streampos size = input.tellg();
    if (size < 0) throw std::runtime_error("cannot determine file size: " + path);
    return static_cast<std::uint64_t>(size);
}

inline Bytes readAt(const std::string& path, std::uint64_t offset, std::uint64_t length) {
    std::ifstream input(path, std::ios::binary);
    if (!input) throw std::runtime_error("cannot open file: " + path);
    input.seekg(static_cast<std::streamoff>(offset), std::ios::beg);
    Bytes result(static_cast<std::size_t>(length));
    if (length != 0) {
        input.read(reinterpret_cast<char*>(result.data()), static_cast<std::streamsize>(length));
        if (!input) throw std::runtime_error("short read at offset " + std::to_string(offset));
    }
    return result;
}

inline BatchInfo loadBatchInfo(const std::string& path) {
    Bytes fixed = readAt(path, 0, BATCH_FIXED_HEADER_SIZE);
    if (std::memcmp(fixed.data(), BATCH_MAGIC, 8) != 0) {
        throw std::runtime_error("bad batch magic: " + path);
    }
    const std::uint16_t version = static_cast<std::uint16_t>(getLE32(fixed.data() + 8) & 0xffffU);
    if (version != FORMAT_VERSION) throw std::runtime_error("unsupported batch version");

    BatchInfo batch;
    batch.header_block_length = getLE32(fixed.data() + 10);
    batch.seed = getLE64(fixed.data() + 14);
    batch.frame_count = getLE32(fixed.data() + 22);
    batch.palette_count = static_cast<std::uint16_t>(getLE32(fixed.data() + 26) & 0xffffU);
    const std::uint32_t entrySize = getLE32(fixed.data() + 28);
    batch.directory_offset = getLE64(fixed.data() + 32);
    batch.directory_length = getLE32(fixed.data() + 40);

    if (entrySize != DIRECTORY_ENTRY_SIZE) throw std::runtime_error("bad directory entry size");
    if (batch.header_block_length < BATCH_FIXED_HEADER_SIZE) throw std::runtime_error("bad header block length");
    const std::uint64_t expectedDirectoryOffset = BATCH_FIXED_HEADER_SIZE +
                                                  static_cast<std::uint64_t>(batch.palette_count) * 4ULL;
    if (batch.directory_offset != expectedDirectoryOffset) throw std::runtime_error("directory offset mismatch");
    if (batch.directory_length != static_cast<std::uint64_t>(batch.frame_count) * DIRECTORY_ENTRY_SIZE) {
        throw std::runtime_error("directory length mismatch");
    }
    if (batch.header_block_length != batch.directory_offset + batch.directory_length + 4U) {
        throw std::runtime_error("header block length mismatch");
    }

    Bytes header = readAt(path, 0, batch.header_block_length);
    const std::uint32_t storedCrc = getLE32(header.data() + batch.header_block_length - 4);
    const std::uint32_t actualCrc = crc32Bytes(header.data(), batch.header_block_length - 4);
    if (storedCrc != actualCrc) throw std::runtime_error("batch header CRC mismatch");

    batch.global_palette.assign(batch.palette_count * 4U, 0);
    std::memcpy(batch.global_palette.data(), header.data() + BATCH_FIXED_HEADER_SIZE,
                batch.palette_count * 4U);
    batch.global_palette_sha256 = Sha256::hashBytes(batch.global_palette);

    batch.directory.reserve(batch.frame_count);
    for (std::uint32_t i = 0; i < batch.frame_count; ++i) {
        const std::size_t offset = static_cast<std::size_t>(batch.directory_offset +
                                                            static_cast<std::uint64_t>(i) * DIRECTORY_ENTRY_SIZE);
        DirectoryEntry entry;
        entry.frame_id = getLE32(header.data() + offset);
        entry.sequence = getLE32(header.data() + offset + 4);
        entry.start_offset = getLE64(header.data() + offset + 8);
        entry.wire_length = getLE64(header.data() + offset + 16);
        entry.anomaly_flags = getLE32(header.data() + offset + 24);
        if (entry.sequence != i) throw std::runtime_error("directory sequence order mismatch");
        if (entry.wire_length < 8 + BlockEcc72::WIRE_BYTES ||
            (entry.wire_length - 8) % BlockEcc72::WIRE_BYTES != 0) {
            throw std::runtime_error("bad frame wire length for sequence " + std::to_string(i));
        }
        batch.directory.push_back(entry);
    }
    return batch;
}

}  // namespace gsb
