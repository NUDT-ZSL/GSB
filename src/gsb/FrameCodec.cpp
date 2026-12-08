#include "gsb/FrameCodec.h"

#include <cstring>

#include "gsb/EccBlock.h"
#include "gsb/Sha256.h"

namespace gsb {

namespace {

constexpr std::uint64_t kBodyBaseBit = static_cast<std::uint64_t>(CANONICAL_PREFIX_SIZE) * 8ULL;

void addRange(std::vector<SegmentRange>& ranges, const std::string& id, const std::string& category,
              std::uint64_t startBit, std::uint64_t endBit) {
    ranges.push_back(SegmentRange{id, category, startBit, endBit});
}

void mapEccFaults(FrameAccount& account, const std::vector<SegmentRange>& ranges,
                  const std::vector<EccFault>& eccFaults) {
    for (const EccFault& eccFault : eccFaults) {
        BitFaultRecord record;
        record.ecc_block = eccFault.blockIndex;
        record.syndrome = eccFault.syndrome;
        record.corrected = eccFault.corrected;

        if (eccFault.canonicalDataBit >= 0) {
            const std::uint64_t canonicalBit =
                static_cast<std::uint64_t>(eccFault.blockIndex) * 64ULL +
                static_cast<std::uint64_t>(eccFault.canonicalDataBit);
            record.canonical_bit_offset = canonicalBit;
            record.wire_block_bit_offset = eccFault.wireBitOffset;
            record.wire_frame_bit_offset = 64ULL +
                                            static_cast<std::uint64_t>(eccFault.blockIndex) * 72ULL +
                                            static_cast<std::uint64_t>(eccFault.wireBitOffset);

            const SegmentRange* containing = nullptr;
            for (const SegmentRange& range : ranges) {
                if (canonicalBit >= range.start_bit && canonicalBit < range.end_bit) {
                    containing = &range;
                    break;
                }
            }
            if (containing != nullptr) {
                record.category = containing->category;
                record.segment_id = containing->id;
                record.bit_offset = static_cast<int>(canonicalBit - containing->start_bit);
            } else {
                record.category = "canonical_image";
                record.segment_id = "canonical_prefix_or_tail";
                record.bit_offset = static_cast<int>(canonicalBit);
            }
        } else {
            record.category = "ecc_parity";
            record.segment_id = "ecc_block." + std::to_string(eccFault.blockIndex) + ".parity";
            record.bit_offset = eccFault.wireBitOffset;
            record.wire_block_bit_offset = eccFault.wireBitOffset;
            record.wire_frame_bit_offset = 64ULL +
                                            static_cast<std::uint64_t>(eccFault.blockIndex) * 72ULL +
                                            static_cast<std::uint64_t>(eccFault.wireBitOffset);
        }
        account.bit_errors.push_back(record);
    }
}

void parseFrameBody(const Bytes& canonical, std::uint32_t bodyAlignedBytes,
                    const BatchInfo& batch, FrameAccount& account,
                    std::vector<SegmentRange>& ranges) {
    BitReader reader(canonical.data() + CANONICAL_PREFIX_SIZE, bodyAlignedBytes);

    auto readField = [&](const std::string& id, const std::string& category, int width) -> std::uint64_t {
        const std::uint64_t start = kBodyBaseBit + reader.positionBits();
        const std::uint64_t value = reader.readBits(width);
        const std::uint64_t end = kBodyBaseBit + reader.positionBits();
        addRange(ranges, id, category, start, end);
        return value;
    };

    account.organization.warp_count = static_cast<std::uint32_t>(readField("org.warp_count", "header_field", 5));
    account.organization.weft_count = static_cast<std::uint32_t>(readField("org.weft_count", "header_field", 7));
    account.organization.tie_up_count = static_cast<std::uint32_t>(readField("org.tie_up_count", "header_field", 6));
    account.organization.draft_width = static_cast<std::uint32_t>(readField("org.draft_width", "header_field", 9));
    account.organization.draft_height = static_cast<std::uint32_t>(readField("org.draft_height", "header_field", 11));
    account.organization.draft_style = static_cast<std::uint32_t>(readField("org.draft_style", "header_field", 3));
    account.organization.index_width_bits =
        static_cast<std::uint32_t>(readField("header.index_width", "header_field", 4));
    account.context_mode = static_cast<std::uint8_t>(readField("header.context_mode", "header_field", 2));

    const std::uint64_t flagStart = kBodyBaseBit + reader.positionBits();
    const std::uint8_t flagWord = reader.readU8();
    addRange(ranges, "flag_group", "flag_group", flagStart, flagStart + 8);
    account.flags.warp_face = (flagWord & 0x80U) != 0;
    account.flags.weft_face = (flagWord & 0x40U) != 0;
    account.flags.reinforced_edge = (flagWord & 0x20U) != 0;
    account.flags.has_tie_up = (flagWord & 0x10U) != 0;
    account.flags.has_extension = (flagWord & 0x08U) != 0;
    account.flags.local_index_override = (flagWord & 0x04U) != 0;
    account.flags.padding_bits = static_cast<std::uint8_t>(flagWord & 0x03U);

    account.index_count = static_cast<std::uint32_t>(readField("header.cell_count", "header_field", 20));
    account.organization.matrix_width =
        static_cast<std::uint32_t>(readField("header.matrix_width", "header_field", 12));
    account.organization.matrix_height =
        static_cast<std::uint32_t>(readField("header.matrix_height", "header_field", 13));
    const std::uint32_t extensionCount =
        static_cast<std::uint32_t>(readField("header.extension_count", "header_field", 4));
    if (extensionCount > 1) throw FrameDecodeError("unsupported multiple extension blocks");

    if (account.context_mode == CONTEXT_LOCAL_REDEFINE) {
        const std::uint64_t start = kBodyBaseBit + reader.positionBits();
        account.local_palette_count = reader.readU8();
        account.local_palette.resize(account.local_palette_count);
        for (std::uint32_t& color : account.local_palette) color = reader.readU32();
        addRange(ranges, "context.local_palette_table", "index_context", start,
                 kBodyBaseBit + reader.positionBits());
    }

    const std::uint64_t indexStart = kBodyBaseBit + reader.positionBits();
    const std::uint32_t indexWidth = account.organization.index_width_bits;
    if (indexWidth == 0 || indexWidth > 32) throw FrameDecodeError("unsupported index bit width");
    account.indices.resize(account.index_count);
    for (std::uint32_t& index : account.indices) index = static_cast<std::uint32_t>(reader.readBits(indexWidth));
    addRange(ranges, "palette_indices", "palette_index", indexStart,
             kBodyBaseBit + reader.positionBits());
    account.indices_sha256 = Sha256::hashU32Vector(account.indices);

    const std::size_t beforeAlignment = reader.positionBits();
    reader.alignToByte();
    if (reader.positionBits() > beforeAlignment) {
        addRange(ranges, "body_alignment_padding", "frame_padding",
                 kBodyBaseBit + beforeAlignment, kBodyBaseBit + reader.positionBits());
    }

    const std::uint64_t matrixBits =
        static_cast<std::uint64_t>(account.organization.matrix_width) *
        account.organization.matrix_height;
    if ((matrixBits & 7ULL) != 0) throw FrameDecodeError("organization matrix is not byte aligned");
    const std::uint64_t matrixBytes64 = matrixBits / 8ULL;
    if (matrixBytes64 > MAX_CANONICAL_BYTES) throw FrameDecodeError("organization matrix too large");
    const std::size_t matrixBytes = static_cast<std::size_t>(matrixBytes64);
    const std::uint64_t matrixStart = kBodyBaseBit + reader.positionBits();
    Bytes matrix = reader.readBytes(matrixBytes);
    addRange(ranges, "organization_matrix", "organization_matrix", matrixStart,
             kBodyBaseBit + reader.positionBits());
    account.organization.matrix_bit_count = matrixBits;
    account.organization.matrix_byte_count = matrixBytes64;
    account.organization.matrix_sha256 = Sha256::hashBytes(matrix);

    if (extensionCount == 1) {
        const std::uint64_t extensionStart = kBodyBaseBit + reader.positionBits();
        account.extension.present = true;
        account.extension.tag = reader.readU16();
        account.extension.type = reader.readU8();
        account.extension.declared_length = reader.readU32();
        reader.alignToByte();
        const std::size_t headerEndByte = reader.bytePosition();
        if (headerEndByte > bodyAlignedBytes) throw FrameDecodeError("extension header past body");
        account.extension.actual_length = static_cast<std::uint32_t>(bodyAlignedBytes - headerEndByte);
        Bytes payload = reader.readBytes(account.extension.actual_length);
        account.extension.length_mismatch =
            account.extension.declared_length != account.extension.actual_length;
        account.extension.payload_sha256 = Sha256::hashBytes(payload);
        addRange(ranges, "extension_block", "extension", extensionStart,
                 kBodyBaseBit + static_cast<std::uint64_t>(bodyAlignedBytes) * 8ULL);
        if (account.extension.length_mismatch) {
            account.anomalies.push_back("extension_declared_length_mismatch");
        }
    }

    account.context_source = contextSourceName(account.context_mode);
    const std::string globalId = "global-palette:" + batch.global_palette_sha256.substr(0, 16);
    const std::string restoredId = "global-restored-palette:" + batch.global_palette_sha256.substr(0, 16);
    account.palette_sha256 = batch.global_palette_sha256;

    std::vector<std::uint32_t> resolvedValues;
    resolvedValues.reserve(account.indices.size());
    account.resolved_colors.clear();
    account.resolved_colors.reserve(account.indices.size());

    if (account.context_mode == CONTEXT_LOCAL_REDEFINE) {
        account.context_id = "local-palette:frame-" + std::to_string(account.frame_id);
        if (account.local_palette.size() != account.local_palette_count) {
            throw FrameDecodeError("local palette count mismatch");
        }
        for (std::uint32_t index : account.indices) {
            if (index >= account.local_palette.size()) throw FrameDecodeError("local palette index out of range");
            const std::uint32_t color = account.local_palette[index];
            resolvedValues.push_back(color);
            account.resolved_colors.push_back(colorHex(color));
        }
    } else {
        account.context_id = account.context_mode == CONTEXT_RESTORE_GLOBAL ? restoredId : globalId;
        if (batch.palette_count == 0 || batch.global_palette.size() != batch.palette_count * 4U) {
            throw FrameDecodeError("global palette unavailable");
        }
        for (std::uint32_t index : account.indices) {
            if (index >= batch.palette_count) throw FrameDecodeError("global palette index out of range");
            const std::uint32_t color = getLE32(batch.global_palette.data() +
                                                static_cast<std::size_t>(index) * 4U);
            resolvedValues.push_back(color);
            account.resolved_colors.push_back(colorHex(color));
        }
    }
    account.resolved_sha256 = Sha256::hashU32Vector(resolvedValues);
}

}  // namespace

EncodedFrame encodeFrame(const FrameAccount& frame, const Bytes& organizationMatrix,
                        const Bytes& extensionPayload) {
    EncodedFrame encoded;
    BitWriter writer;
    std::vector<SegmentRange>& ranges = encoded.segments;
    const std::uint64_t base = kBodyBaseBit;

    auto writeFieldRange = [&](const std::string& id, const std::string& category,
                                std::uint64_t value, int width) {
        const std::uint64_t start = base + writer.bitCount();
        writer.writeBits(value, width);
        addRange(ranges, id, category, start, base + writer.bitCount());
    };

    writeFieldRange("org.warp_count", "header_field", frame.organization.warp_count, 5);
    writeFieldRange("org.weft_count", "header_field", frame.organization.weft_count, 7);
    writeFieldRange("org.tie_up_count", "header_field", frame.organization.tie_up_count, 6);
    writeFieldRange("org.draft_width", "header_field", frame.organization.draft_width, 9);
    writeFieldRange("org.draft_height", "header_field", frame.organization.draft_height, 11);
    writeFieldRange("org.draft_style", "header_field", frame.organization.draft_style, 3);
    writeFieldRange("header.index_width", "header_field", frame.organization.index_width_bits, 4);
    writeFieldRange("header.context_mode", "header_field", frame.context_mode, 2);

    const std::uint64_t flagStart = base + writer.bitCount();
    std::uint8_t flagWord = 0;
    if (frame.flags.warp_face) flagWord |= 0x80U;
    if (frame.flags.weft_face) flagWord |= 0x40U;
    if (frame.flags.reinforced_edge) flagWord |= 0x20U;
    if (frame.flags.has_tie_up) flagWord |= 0x10U;
    if (frame.flags.has_extension) flagWord |= 0x08U;
    if (frame.flags.local_index_override) flagWord |= 0x04U;
    flagWord |= static_cast<std::uint8_t>(frame.flags.padding_bits & 0x03U);
    writer.writeBits(flagWord, 8);
    addRange(ranges, "flag_group", "flag_group", flagStart, flagStart + 8);

    writeFieldRange("header.cell_count", "header_field", frame.index_count, 20);
    writeFieldRange("header.matrix_width", "header_field", frame.organization.matrix_width, 12);
    writeFieldRange("header.matrix_height", "header_field", frame.organization.matrix_height, 13);
    writeFieldRange("header.extension_count", "header_field", frame.extension.present ? 1U : 0U, 4);

    if (frame.context_mode == CONTEXT_LOCAL_REDEFINE) {
        const std::uint64_t start = base + writer.bitCount();
        writer.writeBits(static_cast<std::uint64_t>(frame.local_palette.size()), 8);
        for (std::uint32_t color : frame.local_palette) writer.writeBits(color, 32);
        addRange(ranges, "context.local_palette_table", "index_context", start,
                 base + writer.bitCount());
    }

    const std::uint64_t indexStart = base + writer.bitCount();
    for (std::uint32_t index : frame.indices) {
        writer.writeBits(index, static_cast<int>(frame.organization.index_width_bits));
    }
    addRange(ranges, "palette_indices", "palette_index", indexStart, base + writer.bitCount());

    const std::size_t beforeAlignment = writer.bitCount();
    writer.alignToByte(0);
    if (writer.bitCount() > beforeAlignment) {
        addRange(ranges, "body_alignment_padding", "frame_padding",
                 base + beforeAlignment, base + writer.bitCount());
    }

    const std::uint64_t matrixStart = base + writer.bitCount();
    writer.writeBytes(organizationMatrix);
    addRange(ranges, "organization_matrix", "organization_matrix", matrixStart,
             base + writer.bitCount());

    if (frame.extension.present) {
        const std::uint64_t extensionStart = base + writer.bitCount();
        writer.writeBits(frame.extension.tag, 16);
        writer.writeBits(frame.extension.type, 8);
        writer.writeBits(frame.extension.declared_length, 32);
        writer.writeBytes(extensionPayload);
        addRange(ranges, "extension_block", "extension", extensionStart,
                 base + writer.bitCount());
    }
    writer.alignToByte(0);

    const std::uint32_t bodyLogicalBits = static_cast<std::uint32_t>(writer.logicalBitCount());
    Bytes body = writer.takeBytes();
    if (body.size() != frame.organization.matrix_byte_count + 0U) {
        // Body includes headers and indices; matrix size is checked by callers.
    }

    const std::uint32_t canonicalBytes = alignUp32(
        CANONICAL_PREFIX_SIZE + static_cast<std::uint32_t>(body.size()), 8U);
    if (canonicalBytes > MAX_CANONICAL_BYTES) throw FrameDecodeError("canonical frame too large");
    encoded.canonical.assign(canonicalBytes, 0);
    std::memcpy(encoded.canonical.data(), CANONICAL_MAGIC, 4);
    putLE32(encoded.canonical, 4, canonicalBytes);
    putLE32(encoded.canonical, 8, frame.frame_id);
    putLE32(encoded.canonical, 12, frame.sequence);
    putLE32(encoded.canonical, 16, bodyLogicalBits);
    putLE32(encoded.canonical, 20, static_cast<std::uint32_t>(body.size()));
    putLE32(encoded.canonical, 24, 0);
    putLE32(encoded.canonical, 28, FORMAT_VERSION);
    std::memcpy(encoded.canonical.data() + CANONICAL_PREFIX_SIZE, body.data(), body.size());
    encoded.crc32 = crc32Bytes(encoded.canonical.data(), encoded.canonical.size());
    putLE32(encoded.canonical, 24, encoded.crc32);

    const std::uint64_t tailStart = base + static_cast<std::uint64_t>(body.size()) * 8ULL;
    const std::uint64_t tailEnd = static_cast<std::uint64_t>(canonicalBytes) * 8ULL;
    if (tailEnd > tailStart) addRange(ranges, "frame_tail_padding", "frame_padding", tailStart, tailEnd);

    const BlockEcc72 ecc;
    encoded.wire.reserve(8 + encoded.canonical.size() / 8U * BlockEcc72::WIRE_BYTES);
    encoded.wire.insert(encoded.wire.end(), FRAME_SYNC, FRAME_SYNC + 8);
    for (std::size_t offset = 0; offset < encoded.canonical.size(); offset += 8U) {
        std::uint8_t block[BlockEcc72::WIRE_BYTES];
        ecc.encode(encoded.canonical.data() + offset, block);
        encoded.wire.insert(encoded.wire.end(), block, block + BlockEcc72::WIRE_BYTES);
    }
    return encoded;
}

void decodeFrameWire(const Bytes& wire, const BatchInfo& batch, FrameAccount& account,
                    const DecodeOptions& options) {
    if (wire.size() < 8 + BlockEcc72::WIRE_BYTES) throw FrameDecodeError("frame wire too short");
    if (std::memcmp(wire.data(), FRAME_SYNC, 8) != 0) throw FrameDecodeError("frame sync mismatch");
    if ((wire.size() - 8) % BlockEcc72::WIRE_BYTES != 0) throw FrameDecodeError("ECC body length not block aligned");

    const BlockEcc72 ecc;
    const int blockCount = static_cast<int>((wire.size() - 8) / BlockEcc72::WIRE_BYTES);

    std::uint8_t firstData[8];
    EccFault firstFault;
    if (!ecc.decode(wire.data() + 8, firstData, &firstFault, 0)) {
        throw FrameDecodeError("first ECC block is uncorrectable");
    }
    if (std::memcmp(firstData, CANONICAL_MAGIC, 4) != 0) throw FrameDecodeError("canonical magic mismatch");
    const std::uint32_t canonicalBytes = getLE32(firstData + 4);
    if (canonicalBytes < CANONICAL_PREFIX_SIZE || canonicalBytes % 8U != 0 ||
        canonicalBytes > MAX_CANONICAL_BYTES) {
        throw FrameDecodeError("canonical length out of range");
    }
    const std::uint64_t expectedWireLength =
        8ULL + static_cast<std::uint64_t>(canonicalBytes) / 8ULL * BlockEcc72::WIRE_BYTES;
    if (wire.size() != expectedWireLength) throw FrameDecodeError("wire length does not match canonical length");

    Bytes canonical(canonicalBytes);
    std::vector<EccFault> eccFaults;
    eccFaults.reserve(2);
    for (int block = 0; block < blockCount; ++block) {
        std::uint8_t data[8];
        EccFault fault;
        const bool ok = ecc.decode(wire.data() + 8 + static_cast<std::size_t>(block) * 9U,
                                   data, &fault, block);
        if (!ok) throw FrameDecodeError("uncorrectable ECC block " + std::to_string(block));
        if (fault.corrected) eccFaults.push_back(fault);
        std::memcpy(canonical.data() + static_cast<std::size_t>(block) * 8U, data, 8);
    }

    const std::uint32_t storedCrc = getLE32(canonical.data() + 24);
    if (options.verify_crc) {
        Crc32 crc;
        crc.update(canonical.data(), 24);
        const std::uint8_t zeroCrc[4] = {0, 0, 0, 0};
        crc.update(zeroCrc, 4);
        crc.update(canonical.data() + 28, canonical.size() - 28);
        if (crc.value() != storedCrc) throw FrameDecodeError("canonical CRC mismatch");
    }
    if (std::memcmp(canonical.data(), CANONICAL_MAGIC, 4) != 0) throw FrameDecodeError("canonical magic mismatch");
    if (getLE32(canonical.data() + 28) != FORMAT_VERSION) throw FrameDecodeError("unsupported canonical version");

    account.frame_id = getLE32(canonical.data() + 8);
    account.sequence = getLE32(canonical.data() + 12);
    const std::uint32_t bodyLogicalBits = getLE32(canonical.data() + 16);
    const std::uint32_t bodyAlignedBytes = getLE32(canonical.data() + 20);
    if (bodyAlignedBytes > canonicalBytes - CANONICAL_PREFIX_SIZE) {
        throw FrameDecodeError("body length past canonical image");
    }
    if (static_cast<std::uint64_t>(bodyLogicalBits) > static_cast<std::uint64_t>(bodyAlignedBytes) * 8ULL) {
        throw FrameDecodeError("logical body bit count inconsistent");
    }

    std::vector<SegmentRange> ranges;
    parseFrameBody(canonical, bodyAlignedBytes, batch, account, ranges);
    mapEccFaults(account, ranges, eccFaults);

    if (!account.bit_errors.empty()) {
        account.anomalies.push_back("bit_error_detected_and_corrected");
        account.status = account.extension.length_mismatch
                             ? "bit_corrected+extension_length_mismatch"
                             : "bit_corrected";
    } else if (account.extension.length_mismatch) {
        account.status = "extension_length_mismatch";
    } else {
        account.status = "ok";
    }
    account.recoverable = true;
    account.needs_reexport = false;
}

}  // namespace gsb
