#include "gsb/SelfTest.h"

#include <cassert>
#include <cstring>
#include <iostream>
#include <string>

#include "gsb/BitStream.h"
#include "gsb/EccBlock.h"
#include "gsb/FrameCodec.h"
#include "gsb/Sha256.h"

namespace gsb {

namespace {

void check(bool condition, const std::string& message) {
    if (!condition) throw std::runtime_error("selftest failed: " + message);
}

void testHashesAndCrc() {
    check(Sha256::hashString("abc") ==
              "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad",
          "SHA-256 abc vector");
    const std::string input = "123456789";
    check(crc32Bytes(reinterpret_cast<const std::uint8_t*>(input.data()), input.size()) ==
              0xcbf43926U,
          "CRC32 check value");
}

void testBitStream() {
    BitWriter writer;
    writer.writeBits(0x1234ULL, 13);
    writer.writeBits(0x7fULL, 7);
    writer.writeBit(true);
    writer.writeBits(0x2aULL, 6);
    BitReader reader(writer.bytes());
    check(reader.readBits(13) == 0x1234ULL, "13-bit cross-byte field");
    check(reader.readBits(7) == 0x7fULL, "7-bit field");
    check(reader.readBit() == true, "single bit");
    check(reader.readBits(6) == 0x2aULL, "6-bit field");
}

void testEccPositioning() {
    const BlockEcc72 ecc;
    Rng rng(0x51f15eEDULL);
    for (int trial = 0; trial < 16; ++trial) {
        std::uint8_t data[8];
        for (std::uint8_t& byte : data) byte = rng.nextU8();
        std::uint8_t wire[BlockEcc72::WIRE_BYTES];
        ecc.encode(data, wire);

        std::uint8_t cleanData[8];
        EccFault cleanFault;
        check(ecc.decode(wire, cleanData, &cleanFault, 0), "clean ECC decode");
        check(std::memcmp(cleanData, data, 8) == 0 && !cleanFault.corrected, "clean ECC data");

        for (int position = 0; position < BlockEcc72::WIRE_BITS; ++position) {
            std::uint8_t corrupted[BlockEcc72::WIRE_BYTES];
            std::memcpy(corrupted, wire, sizeof(wire));
            corrupted[position / 8] ^= static_cast<std::uint8_t>(1U << (7 - position % 8));

            std::uint8_t corrected[8];
            EccFault fault;
            const bool ok = ecc.decode(corrupted, corrected, &fault, 42);
            check(ok, "single-bit ECC decode at position " + std::to_string(position));
            check(fault.corrected && fault.wireBitOffset == position,
                  "ECC exact wire offset " + std::to_string(position) + " got " +
                      std::to_string(fault.wireBitOffset));
            check(fault.blockIndex == 42, "ECC block index");
            check(std::memcmp(corrected, data, 8) == 0,
                  "ECC corrected data at position " + std::to_string(position));
        }

        std::uint8_t doubleCorrupt[BlockEcc72::WIRE_BYTES];
        std::memcpy(doubleCorrupt, wire, sizeof(wire));
        doubleCorrupt[0] ^= 0x80U;
        doubleCorrupt[1] ^= 0x80U;
        std::uint8_t doubleData[8];
        EccFault doubleFault;
        check(!ecc.decode(doubleCorrupt, doubleData, &doubleFault, 0), "double-bit detection");
    }
}

void testFrameRoundTrip() {
    FrameAccount frame;
    frame.sequence = 0;
    frame.frame_id = 20001;
    frame.organization.warp_count = 17;
    frame.organization.weft_count = 93;
    frame.organization.tie_up_count = 41;
    frame.organization.draft_width = 257;
    frame.organization.draft_height = 1025;
    frame.organization.draft_style = 5;
    frame.organization.index_width_bits = 5;
    frame.organization.matrix_width = 0;
    frame.organization.matrix_height = 0;
    frame.index_count = 5;
    frame.indices = {0, 7, 31, 12, 25};
    frame.flags.padding_bits = 0b10;
    frame.flags.warp_face = true;
    frame.context_mode = CONTEXT_GLOBAL;

    BatchInfo batch;
    batch.palette_count = 256;
    batch.global_palette.assign(256 * 4U, 0);
    for (std::uint32_t i = 0; i < 256; ++i) {
        putLE32(batch.global_palette, i * 4U, (0xff000000U | (i * 0x010101U)));
    }
    batch.global_palette_sha256 = Sha256::hashBytes(batch.global_palette);

    EncodedFrame encoded = encodeFrame(frame, Bytes{});
    FrameAccount decoded;
    decoded.start_offset = 123;
    decoded.end_offset_exclusive = 123 + encoded.wire.size();
    decoded.byte_length = encoded.wire.size();
    decodeFrameWire(encoded.wire, batch, decoded);

    check(decoded.frame_id == frame.frame_id, "roundtrip frame id");
    check(decoded.organization.warp_count == frame.organization.warp_count, "roundtrip warp");
    check(decoded.organization.weft_count == frame.organization.weft_count, "roundtrip weft");
    check(decoded.organization.draft_width == frame.organization.draft_width, "roundtrip width");
    check(decoded.organization.draft_height == frame.organization.draft_height, "roundtrip height");
    check(decoded.flags.warp_face == true, "roundtrip flag");
    check(decoded.flags.padding_bits == 0b10U, "roundtrip padding");
    check(decoded.indices == frame.indices, "roundtrip indices");
    check(decoded.context_source == "global", "roundtrip context");
    check(decoded.bit_errors.empty(), "clean roundtrip has no faults");
}

}  // namespace

int runSelfTest() {
    testHashesAndCrc();
    testBitStream();
    testEccPositioning();
    testFrameRoundTrip();
    std::cout << "GSB self-test OK: hash/crc, bit packing, 72-bit ECC positioning, frame roundtrip\n";
    return 0;
}

}  // namespace gsb
