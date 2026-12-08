#pragma once

#include <cstddef>
#include <cstdint>
#include <cstring>
#include <stdexcept>
#include <vector>

namespace gsb {

using Bytes = std::vector<std::uint8_t>;

inline std::uint32_t alignUp32(std::uint32_t value, std::uint32_t alignment) {
    return (value + alignment - 1U) & ~(alignment - 1U);
}

inline std::uint64_t alignUp64(std::uint64_t value, std::uint64_t alignment) {
    return (value + alignment - 1U) & ~(alignment - 1U);
}

inline void putLE32(Bytes& out, std::size_t offset, std::uint32_t value) {
    if (offset + 4 > out.size()) out.resize(offset + 4, 0);
    out[offset] = static_cast<std::uint8_t>(value & 0xffU);
    out[offset + 1] = static_cast<std::uint8_t>((value >> 8) & 0xffU);
    out[offset + 2] = static_cast<std::uint8_t>((value >> 16) & 0xffU);
    out[offset + 3] = static_cast<std::uint8_t>((value >> 24) & 0xffU);
}

inline void putLE16(Bytes& out, std::size_t offset, std::uint16_t value) {
    if (offset + 2 > out.size()) out.resize(offset + 2, 0);
    out[offset] = static_cast<std::uint8_t>(value & 0xffU);
    out[offset + 1] = static_cast<std::uint8_t>((value >> 8) & 0xffU);
}

inline std::uint16_t getLE16(const std::uint8_t* data) {
    return static_cast<std::uint16_t>(data[0] | (static_cast<std::uint16_t>(data[1]) << 8));
}

inline std::uint32_t getLE32(const std::uint8_t* data) {
    return static_cast<std::uint32_t>(data[0]) |
           (static_cast<std::uint32_t>(data[1]) << 8) |
           (static_cast<std::uint32_t>(data[2]) << 16) |
           (static_cast<std::uint32_t>(data[3]) << 24);
}

inline void putLE64(Bytes& out, std::size_t offset, std::uint64_t value) {
    if (offset + 8 > out.size()) out.resize(offset + 8, 0);
    for (int i = 0; i < 8; ++i) {
        out[offset + i] = static_cast<std::uint8_t>((value >> (8 * i)) & 0xffULL);
    }
}

inline std::uint64_t getLE64(const std::uint8_t* data) {
    std::uint64_t value = 0;
    for (int i = 0; i < 8; ++i) value |= static_cast<std::uint64_t>(data[i]) << (8 * i);
    return value;
}

inline std::uint64_t loadBE64(const std::uint8_t* data) {
    std::uint64_t value = 0;
    for (int i = 0; i < 8; ++i) value = (value << 8) | data[i];
    return value;
}

inline void storeBE64(std::uint8_t* data, std::uint64_t value) {
    for (int i = 7; i >= 0; --i) {
        data[i] = static_cast<std::uint8_t>(value & 0xffULL);
        value >>= 8;
    }
}

class BitWriter {
public:
    void writeBit(bool value) {
        ++logicalBits_;
        putRawBit(value);
    }

    void writeBits(std::uint64_t value, int width) {
        if (width < 0 || width > 64) throw std::invalid_argument("BitWriter width out of range");
        logicalBits_ += static_cast<std::size_t>(width);
        for (int bit = width - 1; bit >= 0; --bit) {
            putRawBit((value >> bit) & 1ULL);
        }
    }

    void writeBytes(const std::uint8_t* data, std::size_t length) {
        if (length == 0) return;
        if ((totalBits_ & 7U) == 0) {
            out_.insert(out_.end(), data, data + length);
            totalBits_ += length * 8U;
            logicalBits_ += length * 8U;
        } else {
            for (std::size_t i = 0; i < length; ++i) writeBits(data[i], 8);
        }
    }

    void writeBytes(const Bytes& data) {
        writeBytes(data.data(), data.size());
    }

    void alignToByte(std::uint8_t fillBit = 0) {
        while ((totalBits_ & 7U) != 0) putRawBit(fillBit != 0);
    }

    const Bytes& bytes() const { return out_; }
    Bytes takeBytes() { return std::move(out_); }
    std::size_t bitCount() const { return totalBits_; }
    std::size_t logicalBitCount() const { return logicalBits_; }
    std::size_t byteSize() const { return out_.size(); }

private:
    void putRawBit(bool value) {
        const std::size_t byteIndex = totalBits_ >> 3;
        if (byteIndex >= out_.size()) out_.resize(byteIndex + 1, 0);
        const int shift = 7 - static_cast<int>(totalBits_ & 7U);
        if (value) out_[byteIndex] |= static_cast<std::uint8_t>(1U << shift);
        ++totalBits_;
    }

    Bytes out_;
    std::size_t totalBits_ = 0;
    std::size_t logicalBits_ = 0;
};

class BitReader {
public:
    BitReader(const Bytes& data) : data_(data.data()), byteSize_(data.size()), sizeBits_(data.size() * 8U) {}

    BitReader(const std::uint8_t* data, std::size_t byteSize)
        : data_(data), byteSize_(byteSize), sizeBits_(byteSize * 8U) {}

    bool readBit() {
        if (position_ >= sizeBits_) throw std::out_of_range("BitReader read past end");
        const std::uint8_t byte = data_[position_ >> 3];
        const int shift = 7 - static_cast<int>(position_ & 7U);
        const bool value = ((byte >> shift) & 1U) != 0;
        ++position_;
        return value;
    }

    std::uint64_t readBits(int width) {
        if (width < 0 || width > 64) throw std::invalid_argument("BitReader width out of range");
        std::uint64_t value = 0;
        for (int i = 0; i < width; ++i) value = (value << 1) | (readBit() ? 1ULL : 0ULL);
        return value;
    }

    std::uint32_t readU32() { return static_cast<std::uint32_t>(readBits(32)); }
    std::uint16_t readU16() { return static_cast<std::uint16_t>(readBits(16)); }
    std::uint8_t readU8() { return static_cast<std::uint8_t>(readBits(8)); }

    void alignToByte() {
        position_ = (position_ + 7U) & ~static_cast<std::size_t>(7U);
        if (position_ > sizeBits_) throw std::out_of_range("BitReader alignment past end");
    }

    Bytes readBytes(std::size_t length) {
        Bytes result(length);
        if (length == 0) return result;
        if ((position_ & 7U) == 0) {
            const std::size_t offset = position_ >> 3;
            if (offset + length > byteSize_) throw std::out_of_range("BitReader bytes past end");
            std::memcpy(result.data(), data_ + offset, length);
            position_ += length * 8U;
        } else {
            for (std::size_t i = 0; i < length; ++i) result[i] = readU8();
        }
        return result;
    }

    std::size_t positionBits() const { return position_; }
    std::size_t bytePosition() const { return position_ >> 3; }
    std::size_t remainingBits() const { return sizeBits_ - position_; }
    std::size_t sizeBytes() const { return byteSize_; }

private:
    const std::uint8_t* data_;
    std::size_t byteSize_;
    std::size_t sizeBits_;
    std::size_t position_ = 0;
};

class Crc32 {
public:
    Crc32() {
        for (std::uint32_t i = 0; i < 256; ++i) {
            std::uint32_t value = i;
            for (int bit = 0; bit < 8; ++bit) {
                value = (value & 1U) ? (0xEDB88320U ^ (value >> 1)) : (value >> 1);
            }
            table_[i] = value;
        }
    }

    void update(const std::uint8_t* data, std::size_t length) {
        for (std::size_t i = 0; i < length; ++i) {
            crc_ = table_[(crc_ ^ data[i]) & 0xffU] ^ (crc_ >> 8);
        }
    }

    void update(const Bytes& data) { update(data.data(), data.size()); }

    std::uint32_t value() const { return crc_ ^ 0xffffffffU; }

private:
    std::uint32_t table_[256]{};
    std::uint32_t crc_ = 0xffffffffU;
};

inline std::uint32_t crc32Bytes(const std::uint8_t* data, std::size_t length) {
    Crc32 crc;
    crc.update(data, length);
    return crc.value();
}

class Rng {
public:
    explicit Rng(std::uint64_t seed = 0x123456789abcdef0ULL) : state_(seed) {}

    std::uint64_t nextU64() {
        std::uint64_t z = (state_ += 0x9e3779b97f4a7c15ULL);
        z = (z ^ (z >> 30)) * 0xbf58476d1ce4e5b9ULL;
        z = (z ^ (z >> 27)) * 0x94d049bb133111ebULL;
        return z ^ (z >> 31);
    }

    std::uint32_t nextU32() { return static_cast<std::uint32_t>(nextU64() >> 32); }
    std::uint8_t nextU8() { return static_cast<std::uint8_t>(nextU64() >> 56); }

    std::uint64_t uniform(std::uint64_t exclusiveUpper) {
        if (exclusiveUpper == 0) throw std::invalid_argument("Rng::uniform zero");
        return nextU64() % exclusiveUpper;
    }

    template <class T>
    T uniformT(T exclusiveUpper) {
        return static_cast<T>(uniform(static_cast<std::uint64_t>(exclusiveUpper)));
    }

private:
    std::uint64_t state_;
};

}  // namespace gsb
