#include "gsb/Generator.h"

#include <algorithm>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <limits>

#include "gsb/AccountJson.h"
#include "gsb/EccBlock.h"
#include "gsb/FrameCodec.h"
#include "gsb/Sha256.h"
#include "gsb/TruthJson.h"

namespace gsb {

namespace {

namespace fs = std::filesystem;

enum class FrameRole { Ok, ExtensionMismatch, BitFault, Damage };

std::vector<std::uint32_t> makeGlobalPalette(std::uint64_t seed) {
    std::vector<std::uint32_t> palette(256);
    const std::uint32_t seedByte = static_cast<std::uint32_t>(seed & 0xffULL);
    for (std::uint32_t i = 0; i < palette.size(); ++i) {
        const std::uint8_t red = static_cast<std::uint8_t>((i * 53U + seedByte * 17U) & 0xffU);
        const std::uint8_t green = static_cast<std::uint8_t>((i * 117U + seedByte * 31U + 91U) & 0xffU);
        const std::uint8_t blue = static_cast<std::uint8_t>((i * 199U + seedByte * 7U + 37U) & 0xffU);
        palette[i] = (static_cast<std::uint32_t>(red) << 24) |
                     (static_cast<std::uint32_t>(green) << 16) |
                     (static_cast<std::uint32_t>(blue) << 8) | 0xffU;
    }
    return palette;
}

Bytes paletteToLittleEndianBytes(const std::vector<std::uint32_t>& palette) {
    Bytes bytes;
    bytes.reserve(palette.size() * 4U);
    for (std::uint32_t color : palette) {
        Bytes one(4);
        putLE32(one, 0, color);
        bytes.insert(bytes.end(), one.begin(), one.end());
    }
    return bytes;
}

void fillRandomBytes(Bytes& data, std::uint64_t seed) {
    Rng rng(seed);
    std::size_t offset = 0;
    while (offset < data.size()) {
        const std::uint64_t value = rng.nextU64();
        const std::size_t take = std::min<std::size_t>(8, data.size() - offset);
        std::memcpy(data.data() + offset, &value, take);
        offset += take;
    }
}

void corruptRange(std::ofstream& output, std::uint64_t start, std::uint64_t end,
                  std::uint64_t seed) {
    Rng rng(seed);
    std::vector<std::uint8_t> chunk(1U << 16);
    std::uint64_t position = start;
    while (position < end) {
        const std::size_t length = static_cast<std::size_t>(std::min<std::uint64_t>(chunk.size(), end - position));
        for (std::size_t offset = 0; offset < length; offset += 8) {
            const std::uint64_t value = rng.nextU64();
            const std::size_t take = std::min<std::size_t>(8, length - offset);
            std::memcpy(chunk.data() + offset, &value, take);
        }
        output.seekp(static_cast<std::streamoff>(position), std::ios::beg);
        output.write(reinterpret_cast<const char*>(chunk.data()), static_cast<std::streamsize>(length));
        position += length;
    }
    output.flush();
}

std::uint8_t contextModeForSequence(std::uint32_t sequence) {
    if (sequence % 8U == 3U) return CONTEXT_LOCAL_REDEFINE;
    if (sequence % 8U == 6U) return CONTEXT_RESTORE_GLOBAL;
    return CONTEXT_GLOBAL;
}

BitFaultRecord injectSingleBitFault(EncodedFrame& encoded, FrameAccount& frame,
                                    std::uint32_t faultOrdinal) {
    const std::vector<SegmentRange>& ranges = encoded.segments;
    std::vector<const SegmentRange*> headerRanges;
    const SegmentRange* flagRange = nullptr;
    const SegmentRange* indexRange = nullptr;
    const SegmentRange* matrixRange = nullptr;
    for (const SegmentRange& range : ranges) {
        if (range.category == "header_field") headerRanges.push_back(&range);
        if (range.id == "flag_group") flagRange = &range;
        if (range.id == "palette_indices") indexRange = &range;
        if (range.id == "organization_matrix") matrixRange = &range;
    }

    struct PlannedTarget {
        const SegmentRange* range;
        std::uint64_t offset;
    };
    std::vector<PlannedTarget> coveragePlan;
    if (flagRange != nullptr) {
        for (std::uint64_t offset = 0; offset < 8U; ++offset) {
            coveragePlan.push_back({flagRange, offset});
        }
    }
    for (const SegmentRange& range : ranges) {
        if (range.category == "header_field") {
            for (std::uint64_t offset = 0; offset < range.bitLength(); ++offset) {
                coveragePlan.push_back({&range, offset});
            }
        }
    }
    if (indexRange != nullptr) {
        const std::uint64_t coveredBits = std::min<std::uint64_t>(64U, indexRange->bitLength());
        for (std::uint64_t offset = 0; offset < coveredBits; ++offset) {
            coveragePlan.push_back({indexRange, offset});
        }
    }
    if (matrixRange != nullptr) {
        const std::uint64_t coveredBits = std::min<std::uint64_t>(64U, matrixRange->bitLength());
        for (std::uint64_t offset = 0; offset < coveredBits; ++offset) {
            coveragePlan.push_back({matrixRange, offset});
        }
    }

    const SegmentRange* target = nullptr;
    std::uint64_t offset = 0;
    if (faultOrdinal < coveragePlan.size()) {
        target = coveragePlan[faultOrdinal].range;
        offset = coveragePlan[faultOrdinal].offset;
    } else {
        const int selector = static_cast<int>(faultOrdinal % 4U);
        if (selector == 0 && !headerRanges.empty()) {
            target = headerRanges[faultOrdinal % headerRanges.size()];
            offset = faultOrdinal % target->bitLength();
        } else if (selector == 1 && flagRange != nullptr) {
            target = flagRange;
            offset = faultOrdinal % 8U;
        } else if (selector == 2 && indexRange != nullptr && indexRange->bitLength() > 0) {
            target = indexRange;
            offset = faultOrdinal % indexRange->bitLength();
        } else if (selector == 3 && matrixRange != nullptr && matrixRange->bitLength() > 0) {
            target = matrixRange;
            offset = faultOrdinal % matrixRange->bitLength();
        } else {
            target = flagRange != nullptr ? flagRange : &ranges.front();
            offset = faultOrdinal % target->bitLength();
        }
    }

    const std::uint64_t canonicalBit = target->start_bit + offset;
    const int block = static_cast<int>(canonicalBit / 64ULL);
    const int dataBit = static_cast<int>(canonicalBit % 64ULL);
    const std::uint64_t wireFrameBit = 64ULL + static_cast<std::uint64_t>(block) * 72ULL + dataBit;
    const std::size_t wireByte = static_cast<std::size_t>(wireFrameBit / 8ULL);
    const int bitInByte = 7 - static_cast<int>(wireFrameBit % 8ULL);
    encoded.wire[wireByte] ^= static_cast<std::uint8_t>(1U << bitInByte);

    BitFaultRecord fault;
    fault.category = target->category;
    fault.segment_id = target->id;
    fault.bit_offset = static_cast<int>(offset);
    fault.canonical_bit_offset = canonicalBit;
    fault.ecc_block = block;
    fault.wire_block_bit_offset = dataBit;
    fault.wire_frame_bit_offset = wireFrameBit;
    fault.syndrome = BlockEcc72{}.dataSyndrome(dataBit);
    fault.corrected = true;
    frame.bit_errors.push_back(fault);
    return fault;
}

struct FrameWriteRecord {
    std::uint32_t sequence = 0;
    std::uint64_t start_offset = 0;
    std::uint64_t end_offset = 0;
    std::uint32_t wire_length = 0;
    std::uint32_t anomaly_flags = 0;
};

}  // namespace

ProfileSpec profileDemo() {
    ProfileSpec spec;
    spec.name = "demo";
    spec.salt = 0x44454d4fULL;
    spec.frame_count = 16;
    spec.variable_matrix = true;
    spec.cell_count_base = 16;
    spec.cell_count_spread = 64;
    spec.empty_first_frame = true;
    spec.include_valid_extensions = true;
    spec.extension_mismatch_count = 2;
    spec.bit_fault_count = 3;
    spec.damage_groups = {{11U}};
    return spec;
}

ProfileSpec profileEmptyFrame() {
    ProfileSpec spec;
    spec.name = "empty-frame";
    spec.salt = 0x454d5054ULL;
    spec.frame_count = 1;
    spec.empty_first_frame = true;
    spec.cell_count_base = 0;
    spec.cell_count_spread = 1;
    return spec;
}

ProfileSpec profileSingleFrame() {
    ProfileSpec spec;
    spec.name = "single-frame";
    spec.salt = 0x53494e47ULL;
    spec.frame_count = 1;
    spec.matrix_width = 32;
    spec.matrix_height = 32;
    spec.cell_count_base = 16;
    spec.cell_count_spread = 32;
    return spec;
}

ProfileSpec profileBaseline() {
    ProfileSpec spec;
    spec.name = "baseline";
    spec.salt = 0x42415345ULL;
    spec.frame_count = 32;
    spec.variable_matrix = true;
    spec.cell_count_base = 24;
    spec.cell_count_spread = 96;
    spec.empty_first_frame = true;
    spec.include_valid_extensions = true;
    return spec;
}

ProfileSpec profileAlignment() {
    ProfileSpec spec;
    spec.name = "alignment";
    spec.salt = 0x414c4947ULL;
    spec.frame_count = 48;
    spec.matrix_width = 128;
    spec.matrix_height = 128;
    spec.cell_count_base = 32;
    spec.cell_count_spread = 128;
    spec.include_valid_extensions = true;
    return spec;
}

ProfileSpec profileBitFaults() {
    ProfileSpec spec;
    spec.name = "bitfault";
    spec.salt = 0x42495446ULL;
    spec.frame_count = 256;
    spec.matrix_width = 32;
    spec.matrix_height = 32;
    spec.cell_count_base = 64;
    spec.cell_count_spread = 64;
    spec.bit_fault_count = 256;
    return spec;
}

ProfileSpec profileIndexContext() {
    ProfileSpec spec;
    spec.name = "index-context";
    spec.salt = 0x43545854ULL;
    spec.frame_count = 36;
    spec.matrix_width = 64;
    spec.matrix_height = 64;
    spec.cell_count_base = 32;
    spec.cell_count_spread = 96;
    spec.include_valid_extensions = true;
    spec.extension_mismatch_count = 6;
    spec.bit_fault_count = 2;
    return spec;
}

ProfileSpec profileResync() {
    ProfileSpec spec;
    spec.name = "resync";
    spec.salt = 0x52455359ULL;
    spec.frame_count = 180;
    spec.matrix_width = 64;
    spec.matrix_height = 64;
    spec.cell_count_base = 32;
    spec.cell_count_spread = 64;
    spec.include_valid_extensions = false;
    spec.extension_mismatch_count = 12;
    spec.bit_fault_count = 12;
    spec.damage_groups = {{12U, 13U},
                          {40U, 41U, 42U},
                          {70U, 71U},
                          {100U, 101U, 102U},
                          {130U, 131U},
                          {158U, 159U, 160U}};
    return spec;
}

ProfileSpec profilePerformanceClean() {
    ProfileSpec spec;
    spec.name = "perf-clean";
    spec.salt = 0x50434c45ULL;
    spec.frame_count = 320;
    spec.matrix_width = 2048;
    spec.matrix_height = 2560;
    spec.cell_count_base = 128;
    spec.cell_count_spread = 256;
    spec.include_valid_extensions = true;
    return spec;
}

ProfileSpec profilePerformanceMalformed() {
    ProfileSpec spec;
    spec.name = "perf-malformed";
    spec.salt = 0x504d414cULL;
    spec.frame_count = 320;
    spec.matrix_width = 2048;
    spec.matrix_height = 2560;
    spec.cell_count_base = 128;
    spec.cell_count_spread = 256;
    spec.extension_mismatch_count = 40;
    spec.bit_fault_count = 40;
    spec.damage_groups = {{10U, 11U},
                          {40U, 41U},
                          {80U, 81U},
                          {130U, 131U},
                          {180U, 181U},
                          {240U, 241U},
                          {290U, 291U}};
    return spec;
}

ProfileSpec profilePressure50() {
    ProfileSpec spec;
    spec.name = "pressure50";
    spec.salt = 0x503530ULL;
    spec.frame_count = 480;
    spec.matrix_width = 1536;
    spec.matrix_height = 1536;
    spec.cell_count_base = 128;
    spec.cell_count_spread = 128;
    spec.extension_mismatch_count = 80;
    spec.bit_fault_count = 80;
    spec.damage_groups = {{10U, 11U, 12U, 13U, 14U, 15U, 16U, 17U, 18U, 19U},
                           {68U, 69U, 70U, 71U, 72U, 73U, 74U, 75U, 76U, 77U},
                           {126U, 127U, 128U, 129U, 130U, 131U, 132U, 133U, 134U, 135U},
                           {184U, 185U, 186U, 187U, 188U, 189U, 190U, 191U, 192U, 193U},
                           {242U, 243U, 244U, 245U, 246U, 247U, 248U, 249U, 250U, 251U},
                           {300U, 301U, 302U, 303U, 304U, 305U, 306U, 307U, 308U, 309U},
                           {358U, 359U, 360U, 361U, 362U, 363U, 364U, 365U, 366U, 367U},
                           {416U, 417U, 418U, 419U, 420U, 421U, 422U, 423U, 424U, 425U}};
    return spec;
}

ProfileSpec profileByName(const std::string& name) {
    if (name == "demo") return profileDemo();
    if (name == "empty-frame" || name == "empty") return profileEmptyFrame();
    if (name == "single-frame" || name == "single") return profileSingleFrame();
    if (name == "baseline") return profileBaseline();
    if (name == "alignment") return profileAlignment();
    if (name == "bitfault" || name == "bit-faults") return profileBitFaults();
    if (name == "index-context" || name == "context") return profileIndexContext();
    if (name == "resync") return profileResync();
    if (name == "perf-clean" || name == "clean") return profilePerformanceClean();
    if (name == "perf-malformed" || name == "malformed") return profilePerformanceMalformed();
    if (name == "pressure50" || name == "pressure") return profilePressure50();
    throw std::runtime_error("unknown profile: " + name);
}

std::vector<ProfileSpec> validationProfiles() {
    return {profileDemo(),        profileEmptyFrame(),    profileSingleFrame(),
            profileBaseline(),    profileAlignment(),     profileBitFaults(),
            profileIndexContext(), profileResync(),       profilePerformanceClean(),
            profilePerformanceMalformed(), profilePressure50()};
}

void generateSuite(const std::string& rootDirectory, std::uint64_t seed) {
    fs::create_directories(rootDirectory);
    for (const ProfileSpec& spec : validationProfiles()) {
        generateProfile(spec, (fs::path(rootDirectory) / spec.name).string(), seed);
    }
}

void generateProfile(const ProfileSpec& spec, const std::string& outputDirectory, std::uint64_t seed) {
    fs::create_directories(outputDirectory);
    const std::string archivePath = (fs::path(outputDirectory) / "archive.gsb").string();
    const std::string truthPath = (fs::path(outputDirectory) / "truth.json").string();

    const std::uint32_t frameCount = spec.frame_count;
    if (frameCount == 0) throw std::runtime_error("profile frame count must be positive");

    std::vector<FrameRole> roles(frameCount, FrameRole::Ok);
    for (const auto& group : spec.damage_groups) {
        if (group.empty()) throw std::runtime_error("empty damage group");
        for (std::uint32_t sequence : group) {
            if (sequence >= frameCount) throw std::runtime_error("damage group sequence out of range");
            roles[sequence] = FrameRole::Damage;
        }
    }

    std::vector<std::uint32_t> freeSequences;
    freeSequences.reserve(frameCount);
    for (std::uint32_t i = 0; i < frameCount; ++i) {
        if (roles[i] == FrameRole::Ok) freeSequences.push_back(i);
    }
    Rng roleRng(seed + spec.salt + 0xa17c0deULL);
    for (std::size_t i = freeSequences.size(); i > 1; --i) {
        const std::size_t j = static_cast<std::size_t>(roleRng.uniform(static_cast<std::uint64_t>(i)));
        std::swap(freeSequences[i - 1], freeSequences[j]);
    }
    if (spec.extension_mismatch_count + spec.bit_fault_count > freeSequences.size()) {
        throw std::runtime_error("not enough free frames for requested anomaly counts");
    }
    std::size_t freeCursor = 0;
    for (std::uint32_t i = 0; i < spec.extension_mismatch_count; ++i) {
        roles[freeSequences[freeCursor++]] = FrameRole::ExtensionMismatch;
    }
    for (std::uint32_t i = 0; i < spec.bit_fault_count; ++i) {
        roles[freeSequences[freeCursor++]] = FrameRole::BitFault;
    }

    const std::vector<std::uint32_t> palette = makeGlobalPalette(seed + spec.salt);
    const Bytes paletteBytes = paletteToLittleEndianBytes(palette);
    const std::uint64_t directoryOffset = BATCH_FIXED_HEADER_SIZE + paletteBytes.size();
    const std::uint32_t directoryLength = frameCount * DIRECTORY_ENTRY_SIZE;
    const std::uint64_t crcOffset = directoryOffset + directoryLength;
    const std::uint32_t headerBlockLength = static_cast<std::uint32_t>(crcOffset + 4U);

    std::ofstream archive(archivePath, std::ios::binary | std::ios::trunc);
    if (!archive) throw std::runtime_error("cannot create archive: " + archivePath);

    Bytes fixedHeader(BATCH_FIXED_HEADER_SIZE, 0);
    std::memcpy(fixedHeader.data(), BATCH_MAGIC, 8);
    putLE16(fixedHeader, 8, FORMAT_VERSION);
    putLE32(fixedHeader, 10, headerBlockLength);
    putLE64(fixedHeader, 14, seed);
    putLE32(fixedHeader, 22, frameCount);
    putLE16(fixedHeader, 26, static_cast<std::uint16_t>(palette.size()));
    putLE32(fixedHeader, 28, DIRECTORY_ENTRY_SIZE);
    putLE64(fixedHeader, 32, directoryOffset);
    putLE32(fixedHeader, 40, directoryLength);
    putLE32(fixedHeader, 44, 0);
    archive.write(reinterpret_cast<const char*>(fixedHeader.data()),
                  static_cast<std::streamsize>(fixedHeader.size()));
    archive.write(reinterpret_cast<const char*>(paletteBytes.data()),
                  static_cast<std::streamsize>(paletteBytes.size()));
    const Bytes placeholderDirectory(directoryLength, 0);
    archive.write(reinterpret_cast<const char*>(placeholderDirectory.data()),
                  static_cast<std::streamsize>(placeholderDirectory.size()));
    const Bytes placeholderCrc(4, 0);
    archive.write(reinterpret_cast<const char*>(placeholderCrc.data()), 4);

    std::vector<FrameAccount> truthFrames(frameCount);
    std::vector<FrameWriteRecord> records(frameCount);
    const std::uint32_t indexWidths[5] = {3, 5, 6, 7, 9};
    std::uint32_t faultOrdinal = 0;

    for (std::uint32_t sequence = 0; sequence < frameCount; ++sequence) {
        FrameAccount frame;
        frame.sequence = sequence;
        frame.frame_id = 10000U + sequence;

        const bool emptyPayload = spec.empty_first_frame && sequence == 0;
        std::uint32_t matrixWidth = 0;
        std::uint32_t matrixHeight = 0;
        if (!emptyPayload) {
            if (spec.variable_matrix) {
                matrixWidth = 8U * (1U + (sequence % 8U));
                matrixHeight = 8U * (1U + (sequence % 16U));
            } else {
                matrixWidth = spec.matrix_width;
                matrixHeight = spec.matrix_height;
            }
        }
        const std::uint32_t cellCount = emptyPayload
                                            ? 0U
                                            : spec.cell_count_base +
                                                  (sequence * 37U % std::max(1U, spec.cell_count_spread));
        const std::uint32_t indexWidth = indexWidths[sequence % 5U];
        const std::uint8_t contextMode = contextModeForSequence(sequence);
        const std::uint64_t frameSeed = seed + spec.salt +
                                        static_cast<std::uint64_t>(sequence) * 0x9e3779b97f4a7c15ULL;

        frame.organization.warp_count = 1U + (sequence * 7U % 31U);
        frame.organization.weft_count = 1U + (sequence * 11U % 127U);
        frame.organization.tie_up_count = sequence % 64U;
        frame.organization.draft_width = 8U + (sequence * 13U % 504U);
        frame.organization.draft_height = 8U + (sequence * 17U % 2040U);
        frame.organization.draft_style = sequence % 8U;
        frame.organization.index_width_bits = indexWidth;
        frame.organization.matrix_width = matrixWidth;
        frame.organization.matrix_height = matrixHeight;
        frame.index_count = cellCount;
        frame.context_mode = contextMode;
        frame.flags.warp_face = (sequence & 1U) != 0;
        frame.flags.weft_face = (sequence & 2U) != 0;
        frame.flags.reinforced_edge = (sequence & 4U) != 0;
        frame.flags.has_tie_up = (sequence & 8U) != 0;
        frame.flags.padding_bits = 0b10U;
        frame.flags.local_index_override = contextMode == CONTEXT_LOCAL_REDEFINE;

        const FrameRole role = roles[sequence];
        const bool hasExtension = role == FrameRole::ExtensionMismatch ||
                                  (spec.include_valid_extensions && sequence % 9U == 0U);
        Bytes extensionPayload;
        if (hasExtension) {
            const std::uint32_t actualLength = 24U + (sequence * 13U % 160U);
            extensionPayload.resize(actualLength);
            fillRandomBytes(extensionPayload, frameSeed + 0x4558ULL);
            frame.extension.present = true;
            frame.extension.tag = 0x4558U;
            frame.extension.type = static_cast<std::uint8_t>(0x10U + sequence % 16U);
            frame.extension.actual_length = actualLength;
            frame.extension.payload_sha256 = Sha256::hashBytes(extensionPayload);
            if (role == FrameRole::ExtensionMismatch) {
                const std::int64_t delta = (sequence % 2U == 0U) ? 17 : -11;
                const std::int64_t declared = static_cast<std::int64_t>(actualLength) + delta;
                frame.extension.declared_length = static_cast<std::uint32_t>(declared);
                frame.extension.length_mismatch = true;
                frame.anomalies.push_back("extension_declared_length_mismatch");
                frame.status = "extension_length_mismatch";
            } else {
                frame.extension.declared_length = actualLength;
                frame.extension.length_mismatch = false;
                frame.status = "ok";
            }
            frame.flags.has_extension = true;
        }

        if (contextMode == CONTEXT_LOCAL_REDEFINE) {
            const std::uint32_t localCount = std::min<std::uint32_t>(64U, 1U << indexWidth);
            frame.local_palette_count = localCount;
            frame.local_palette.resize(localCount);
            Rng paletteRng(frameSeed + 0x4c4f4341ULL);
            for (std::uint32_t& color : frame.local_palette) {
                color = (paletteRng.nextU32() & 0xffffff00U) | 0xffU;
            }
            frame.context_source = "local";
            frame.context_id = "local-palette:frame-" + std::to_string(frame.frame_id);
            frame.palette_sha256 = Sha256::hashBytes(paletteBytes);
        } else {
            frame.context_source = contextSourceName(contextMode);
            const std::string paletteHash = Sha256::hashBytes(paletteBytes);
            frame.palette_sha256 = paletteHash;
            frame.context_id = (contextMode == CONTEXT_RESTORE_GLOBAL)
                                   ? "global-restored-palette:" + paletteHash.substr(0, 16)
                                   : "global-palette:" + paletteHash.substr(0, 16);
        }

        Rng indexRng(frameSeed + 0x494e4458ULL);
        const std::uint32_t paletteLimit = contextMode == CONTEXT_LOCAL_REDEFINE
                                               ? frame.local_palette_count
                                               : static_cast<std::uint32_t>(palette.size());
        const std::uint32_t codeLimit = std::min(paletteLimit, 1U << indexWidth);
        frame.indices.resize(cellCount);
        for (std::uint32_t& index : frame.indices) index = static_cast<std::uint32_t>(indexRng.uniform(codeLimit));
        frame.indices_sha256 = Sha256::hashU32Vector(frame.indices);

        std::vector<std::uint32_t> resolvedValues;
        resolvedValues.reserve(frame.indices.size());
        frame.resolved_colors.reserve(frame.indices.size());
        for (std::uint32_t index : frame.indices) {
            const std::uint32_t color = contextMode == CONTEXT_LOCAL_REDEFINE
                                            ? frame.local_palette[index]
                                            : palette[index];
            resolvedValues.push_back(color);
            frame.resolved_colors.push_back(colorHex(color));
        }
        frame.resolved_sha256 = Sha256::hashU32Vector(resolvedValues);

        Bytes matrix;
        if (matrixWidth != 0 && matrixHeight != 0) {
            const std::uint64_t matrixBits = static_cast<std::uint64_t>(matrixWidth) * matrixHeight;
            if (matrixBits % 8ULL != 0) throw std::runtime_error("matrix dimensions must be byte aligned");
            matrix.resize(static_cast<std::size_t>(matrixBits / 8ULL));
            fillRandomBytes(matrix, frameSeed + 0x4d415458ULL);
        }
        frame.organization.matrix_bit_count =
            static_cast<std::uint64_t>(matrixWidth) * matrixHeight;
        frame.organization.matrix_byte_count = matrix.size();
        frame.organization.matrix_sha256 = Sha256::hashBytes(matrix);

        EncodedFrame encoded = encodeFrame(frame, matrix, extensionPayload);
        if (role == FrameRole::BitFault) {
            injectSingleBitFault(encoded, frame, faultOrdinal++);
            frame.anomalies.push_back("bit_error_detected_and_corrected");
            frame.status = frame.extension.length_mismatch
                               ? "bit_corrected+extension_length_mismatch"
                               : "bit_corrected";
        }

        const std::uint64_t startOffset = static_cast<std::uint64_t>(archive.tellp());
        archive.write(reinterpret_cast<const char*>(encoded.wire.data()),
                      static_cast<std::streamsize>(encoded.wire.size()));
        const std::uint64_t endOffset = startOffset + encoded.wire.size();
        frame.start_offset = startOffset;
        frame.end_offset_exclusive = endOffset;
        frame.byte_length = encoded.wire.size();

        std::uint32_t anomalyFlags = 0;
        if (role == FrameRole::ExtensionMismatch) anomalyFlags |= 1U;
        if (role == FrameRole::BitFault) anomalyFlags |= 2U;
        if (role == FrameRole::Damage) anomalyFlags |= 4U;
        records[sequence] = FrameWriteRecord{sequence, startOffset, endOffset,
                                            static_cast<std::uint32_t>(encoded.wire.size()), anomalyFlags};
        truthFrames[sequence] = std::move(frame);
    }

    Bytes directory(directoryLength, 0);
    Crc32 batchCrc;
    batchCrc.update(fixedHeader);
    batchCrc.update(paletteBytes);
    for (std::uint32_t sequence = 0; sequence < frameCount; ++sequence) {
        const FrameWriteRecord& record = records[sequence];
        const std::size_t offset = static_cast<std::size_t>(sequence) * DIRECTORY_ENTRY_SIZE;
        putLE32(directory, offset, truthFrames[sequence].frame_id);
        putLE32(directory, offset + 4, sequence);
        putLE64(directory, offset + 8, record.start_offset);
        putLE64(directory, offset + 16, record.wire_length);
        putLE32(directory, offset + 24, record.anomaly_flags);
    }
    batchCrc.update(directory);
    const std::uint32_t storedBatchCrc = batchCrc.value();

    archive.seekp(static_cast<std::streamoff>(directoryOffset), std::ios::beg);
    archive.write(reinterpret_cast<const char*>(directory.data()),
                  static_cast<std::streamsize>(directory.size()));
    Bytes crcBytes(4);
    putLE32(crcBytes, 0, storedBatchCrc);
    archive.seekp(static_cast<std::streamoff>(crcOffset), std::ios::beg);
    archive.write(reinterpret_cast<const char*>(crcBytes.data()), 4);
    archive.flush();

    std::vector<DamageSegmentTruth> damageTruth;
    for (std::uint32_t segmentIndex = 0; segmentIndex < spec.damage_groups.size(); ++segmentIndex) {
        const std::vector<std::uint32_t>& group = spec.damage_groups[segmentIndex];
        const std::uint32_t firstSequence = group.front();
        const std::uint32_t lastSequence = group.back();
        std::uint64_t damageStart = records[firstSequence].start_offset;
        const std::uint64_t damageEnd = records[lastSequence].end_offset;
        if (segmentIndex % 2U == 1U) damageStart += 16ULL;
        corruptRange(archive, damageStart, damageEnd,
                     seed + spec.salt + 0xd05a0000ULL + segmentIndex);

        DamageSegmentTruth segment;
        segment.index = segmentIndex;
        segment.start_byte = damageStart;
        segment.end_byte_exclusive = damageEnd;
        segment.affected_sequences = group;
        if (lastSequence + 1U < frameCount) {
            segment.has_expected_boundary = true;
            segment.expected_boundary_offset = records[lastSequence + 1U].start_offset;
        }
        damageTruth.push_back(segment);

        for (std::uint32_t sequence : group) {
            FrameAccount& damaged = truthFrames[sequence];
            damaged.recoverable = false;
            damaged.needs_reexport = true;
            damaged.status = "unrecoverable";
            damaged.anomalies.push_back("continuous_corruption_segment_" +
                                        std::to_string(segmentIndex));
        }
    }

    std::uint64_t lastTrustedEnd = headerBlockLength;
    std::uint64_t runAnchor = headerBlockLength;
    for (std::uint32_t sequence = 0; sequence < frameCount; ++sequence) {
        FrameAccount& frame = truthFrames[sequence];
        if (frame.recoverable) {
            if (frame.start_offset != lastTrustedEnd) runAnchor = frame.start_offset;
            frame.resync_start_byte = runAnchor;
            lastTrustedEnd = frame.end_offset_exclusive;
        } else {
            frame.resync_start_byte = runAnchor;
        }
    }
    archive.close();

    TruthManifest truth;
    truth.seed = seed;
    truth.profile = spec.name;
    truth.frame_count = frameCount;
    truth.header_block_length = headerBlockLength;
    truth.global_palette_sha256 = Sha256::hashBytes(paletteBytes);
    truth.global_palette = palette;
    truth.frames = std::move(truthFrames);
    truth.damage_segments = std::move(damageTruth);

    JsonValue truthJson = truthManifestToJson(truth);
    std::ofstream truthOutput(truthPath, std::ios::binary | std::ios::trunc);
    if (!truthOutput) throw std::runtime_error("cannot create truth file: " + truthPath);
    const std::string truthText = truthJson.dump(2);
    truthOutput.write(truthText.data(), static_cast<std::streamsize>(truthText.size()));
    truthOutput.close();
}

}  // namespace gsb
