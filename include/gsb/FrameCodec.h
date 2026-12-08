#pragma once

#include <string>
#include <stdexcept>
#include <vector>

#include "gsb/BitStream.h"
#include "gsb/Model.h"

namespace gsb {

struct SegmentRange {
    std::string id;
    std::string category;
    std::uint64_t start_bit = 0;
    std::uint64_t end_bit = 0;

    std::uint64_t bitLength() const { return end_bit - start_bit; }
};

struct EncodedFrame {
    Bytes wire;
    Bytes canonical;
    std::vector<SegmentRange> segments;
    std::uint32_t crc32 = 0;
};

struct FrameDecodeError : std::runtime_error {
    explicit FrameDecodeError(const std::string& message) : std::runtime_error(message) {}
};

EncodedFrame encodeFrame(const FrameAccount& frame, const Bytes& organizationMatrix,
                        const Bytes& extensionPayload = Bytes{});

// Decodes one complete wire frame. On success fills all recoverable fields.
// Throws FrameDecodeError for structural, ECC-uncorrectable or CRC failures.
void decodeFrameWire(const Bytes& wire, const BatchInfo& batch, FrameAccount& account,
                    const DecodeOptions& options = DecodeOptions{});

}  // namespace gsb
