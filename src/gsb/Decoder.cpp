#include "gsb/Decoder.h"

#include <array>
#include <fstream>
#include <optional>
#include <stdexcept>

#include "gsb/Batch.h"
#include "gsb/EccBlock.h"
#include "gsb/FrameCodec.h"

namespace gsb {

namespace {

class SyncFinder {
public:
    explicit SyncFinder(const std::string& path) : stream_(path, std::ios::binary) {
        if (!stream_) throw std::runtime_error("cannot open archive for sync scan: " + path);
        prefix_.fill(0);
        for (int i = 1; i < 8; ++i) {
            int j = prefix_[i - 1];
            while (j > 0 && FRAME_SYNC[i] != FRAME_SYNC[j]) j = prefix_[j - 1];
            if (FRAME_SYNC[i] == FRAME_SYNC[j]) ++j;
            prefix_[i] = j;
        }
        buffer_.resize(1U << 20);
    }

    bool nextMatch(std::uint64_t& startOffset) {
        while (true) {
            if (position_ >= length_) {
                const std::streamsize readCount = stream_.read(
                    reinterpret_cast<char*>(buffer_.data()),
                    static_cast<std::streamsize>(buffer_.size())).gcount();
                if (readCount <= 0) return false;
                length_ = static_cast<std::size_t>(readCount);
                position_ = 0;
            }

            const unsigned char byte = buffer_[position_++];
            while (state_ > 0 && FRAME_SYNC[state_] != static_cast<char>(byte)) {
                state_ = prefix_[state_ - 1];
            }
            if (FRAME_SYNC[state_] == static_cast<char>(byte)) ++state_;
            ++byteOffset_;

            if (state_ == 8) {
                startOffset = byteOffset_ - 8ULL;
                state_ = prefix_[7];
                return true;
            }
        }
    }

private:
    std::ifstream stream_;
    std::vector<unsigned char> buffer_;
    std::size_t position_ = 0;
    std::size_t length_ = 0;
    std::array<int, 8> prefix_{};
    int state_ = 0;
    std::uint64_t byteOffset_ = 0;
};

std::optional<std::uint64_t> probeWireLength(const std::string& path, std::uint64_t offset,
                                             std::uint64_t fileBytes) {
    Bytes head = readAt(path, offset, 8 + BlockEcc72::WIRE_BYTES);
    if (std::memcmp(head.data(), FRAME_SYNC, 8) != 0) return std::nullopt;

    const BlockEcc72 ecc;
    std::uint8_t firstData[8];
    EccFault fault;
    if (!ecc.decode(head.data() + 8, firstData, &fault, 0)) return std::nullopt;
    if (std::memcmp(firstData, CANONICAL_MAGIC, 4) != 0) return std::nullopt;

    const std::uint32_t canonicalBytes = getLE32(firstData + 4);
    if (canonicalBytes < CANONICAL_PREFIX_SIZE || canonicalBytes % 8U != 0 ||
        canonicalBytes > MAX_CANONICAL_BYTES) {
        return std::nullopt;
    }
    const std::uint64_t wireLength =
        8ULL + static_cast<std::uint64_t>(canonicalBytes) / 8ULL * BlockEcc72::WIRE_BYTES;
    if (offset + wireLength > fileBytes) return std::nullopt;
    return wireLength;
}

bool tryDecodeAt(const std::string& path, std::uint64_t offset, std::uint64_t fileBytes,
                 const BatchInfo& batch, const DecodeOptions& options, FrameAccount& account) {
    const std::optional<std::uint64_t> wireLength = probeWireLength(path, offset, fileBytes);
    if (!wireLength.has_value()) return false;

    Bytes wire = readAt(path, offset, *wireLength);
    account = FrameAccount{};
    account.start_offset = offset;
    account.end_offset_exclusive = offset + *wireLength;
    account.byte_length = *wireLength;
    decodeFrameWire(wire, batch, account, options);
    return true;
}

FrameAccount makeUnrecoverableAccount(const DirectoryEntry& entry, std::uint64_t anchor) {
    FrameAccount account;
    account.sequence = entry.sequence;
    account.frame_id = entry.frame_id;
    account.start_offset = entry.start_offset;
    account.end_offset_exclusive = entry.start_offset + entry.wire_length;
    account.byte_length = entry.wire_length;
    account.resync_start_byte = anchor;
    account.recoverable = false;
    account.needs_reexport = true;
    account.status = "unrecoverable";
    account.anomalies.push_back("frame_header_or_payload_unrecoverable");
    return account;
}

}  // namespace

DecodeSummary decodeArchive(const std::string& archivePath, const DecodeOptions& options,
                            const FrameSink& sink) {
    BatchInfo batch = loadBatchInfo(archivePath);
    DecodeSummary summary;
    summary.file_bytes = fileSize(archivePath);
    summary.frame_count = batch.frame_count;

    std::vector<std::optional<FrameAccount>> accounts(batch.frame_count);
    SyncFinder finder(archivePath);
    std::uint64_t matchOffset = 0;
    while (finder.nextMatch(matchOffset)) {
        try {
            FrameAccount candidate;
            if (tryDecodeAt(archivePath, matchOffset, summary.file_bytes, batch, options, candidate) &&
                candidate.sequence < batch.frame_count) {
                accounts[candidate.sequence] = std::move(candidate);
            }
        } catch (const std::exception&) {
            // A false sync candidate or a damaged frame is rejected and scanning continues.
        }
    }

    for (std::uint32_t sequence = 0; sequence < batch.frame_count; ++sequence) {
        if (accounts[sequence].has_value()) continue;
        const DirectoryEntry& entry = batch.directory[sequence];
        try {
            Bytes wire = readAt(archivePath, entry.start_offset, entry.wire_length);
            FrameAccount account;
            account.start_offset = entry.start_offset;
            account.end_offset_exclusive = entry.start_offset + entry.wire_length;
            account.byte_length = entry.wire_length;
            decodeFrameWire(wire, batch, account, options);
            accounts[sequence] = std::move(account);
        } catch (const std::exception&) {
            accounts[sequence] = makeUnrecoverableAccount(entry, batch.header_block_length);
        }
    }

    std::uint64_t lastTrustedEnd = batch.header_block_length;
    std::uint64_t runAnchor = batch.header_block_length;
    for (std::uint32_t sequence = 0; sequence < batch.frame_count; ++sequence) {
        FrameAccount& account = *accounts[sequence];
        if (account.recoverable) {
            if (account.start_offset != lastTrustedEnd) {
                ResyncEvent event;
                event.segment_index = static_cast<std::uint32_t>(summary.resync_events.size());
                event.gap_start_byte = lastTrustedEnd;
                event.boundary_offset = account.start_offset;
                event.boundary_end_offset = account.end_offset_exclusive;
                event.boundary_sequence = sequence;
                event.boundary_frame_id = account.frame_id;
                summary.resync_events.push_back(event);
                runAnchor = account.start_offset;
            }
            account.resync_start_byte = runAnchor;
            lastTrustedEnd = account.end_offset_exclusive;
            ++summary.recovered_frames;
            if (!account.bit_errors.empty()) ++summary.bit_corrected_frames;
            if (account.extension.length_mismatch) ++summary.extension_mismatch_frames;
        } else {
            account.resync_start_byte = runAnchor;
            ++summary.unrecoverable_frames;
        }
        sink(account);
    }

    return summary;
}

}  // namespace gsb
