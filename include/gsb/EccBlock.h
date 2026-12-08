#pragma once

#include <array>
#include <cstdint>
#include <cstring>

#include "gsb/BitStream.h"

namespace gsb {

struct EccFault {
    int blockIndex = -1;
    int wireBitOffset = -1;
    int canonicalDataBit = -1;
    int syndrome = 0;
    bool corrected = false;
};

// Systematic shortened Hamming(72,64) plus one overall parity bit.
// Wire block layout: 64 unchanged canonical data bits (8 bytes, MSB first),
// then 7 Hamming parity bits in the high seven bits of byte 9 and one
// overall parity bit in its LSB. Every single wire-bit error is located
// by its zero-based offset inside the 72-bit block.
class BlockEcc72 {
public:
    static constexpr int DATA_BITS = 64;
    static constexpr int HAMMING_PARITY_BITS = 7;
    static constexpr int WIRE_BITS = 72;
    static constexpr int WIRE_BYTES = 9;

    BlockEcc72() {
        columnToData_.fill(-1);
        int assigned = 0;
        for (int column = 1; column < 128 && assigned < DATA_BITS; ++column) {
            if (__builtin_popcount(static_cast<unsigned>(column)) < 2) continue;
            dataColumn_[assigned] = column;
            columnToData_[column] = assigned;
            for (int parity = 0; parity < HAMMING_PARITY_BITS; ++parity) {
                if (column & (1 << parity)) {
                    parityMask_[parity] |= 1ULL << (63 - assigned);
                }
            }
            ++assigned;
        }
    }

    int dataSyndrome(int dataBit) const {
        return dataColumn_[dataBit];
    }

    void encode(const std::uint8_t data[8], std::uint8_t wire[WIRE_BYTES]) const {
        const std::uint64_t word = loadBE64(data);
        int parity[HAMMING_PARITY_BITS];
        int parityXor = 0;
        for (int i = 0; i < HAMMING_PARITY_BITS; ++i) {
            parity[i] = __builtin_parityll(word & parityMask_[i]);
            parityXor ^= parity[i];
        }
        const int overall = __builtin_parityll(word) ^ parityXor;
        std::memcpy(wire, data, 8);
        std::uint8_t parityByte = 0;
        for (int i = 0; i < HAMMING_PARITY_BITS; ++i) {
            if (parity[i]) parityByte |= static_cast<std::uint8_t>(1U << (7 - i));
        }
        if (overall) parityByte |= 0x01U;
        wire[8] = parityByte;
    }

    bool decode(const std::uint8_t wire[WIRE_BYTES], std::uint8_t dataOut[8],
                EccFault* fault = nullptr, int blockIndex = -1) const {
        std::uint64_t word = loadBE64(wire);
        const std::uint8_t parityByte = wire[8];
        int receivedParity[HAMMING_PARITY_BITS];
        int receivedParityXor = 0;
        for (int i = 0; i < HAMMING_PARITY_BITS; ++i) {
            receivedParity[i] = (parityByte >> (7 - i)) & 1U;
            receivedParityXor ^= receivedParity[i];
        }
        const int overallReceived = parityByte & 1U;

        int syndrome = 0;
        for (int i = 0; i < HAMMING_PARITY_BITS; ++i) {
            const int calculated = __builtin_parityll(word & parityMask_[i]);
            if (calculated ^ receivedParity[i]) syndrome |= 1 << i;
        }
        const int overallSyndrome = __builtin_parityll(word) ^ receivedParityXor ^ overallReceived;

        if (syndrome == 0 && overallSyndrome == 0) {
            std::memcpy(dataOut, wire, 8);
            return true;
        }

        if (overallSyndrome != 1) return false;

        EccFault localFault;
        localFault.blockIndex = blockIndex;
        localFault.syndrome = syndrome;
        localFault.corrected = true;

        if (syndrome != 0) {
            const int dataBit = columnToData_[syndrome];
            if (dataBit >= 0) {
                word ^= 1ULL << (63 - dataBit);
                localFault.wireBitOffset = dataBit;
                localFault.canonicalDataBit = dataBit;
            } else if ((syndrome & (syndrome - 1)) == 0) {
                const int parityIndex = __builtin_ctz(static_cast<unsigned>(syndrome));
                if (parityIndex < 0 || parityIndex >= HAMMING_PARITY_BITS) return false;
                localFault.wireBitOffset = 64 + parityIndex;
            } else {
                return false;
            }
        } else {
            localFault.wireBitOffset = 71;
        }

        storeBE64(dataOut, word);
        if (fault) *fault = localFault;
        return true;
    }

private:
    std::array<std::uint64_t, HAMMING_PARITY_BITS> parityMask_{};
    std::array<int, DATA_BITS> dataColumn_{};
    std::array<int, 128> columnToData_{};
};

}  // namespace gsb
