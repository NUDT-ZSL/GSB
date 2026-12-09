#pragma once

#include <array>
#include <cstddef>
#include <cstdint>

namespace tilecheck {

class Crc32Ieee {
public:
    Crc32Ieee() = default;

    void update(const uint8_t* data, std::size_t length) {
        static const std::array<uint32_t, 256> table = []() {
            std::array<uint32_t, 256> generated{};
            for (uint32_t i = 0; i < 256; ++i) {
                uint32_t crc = i;
                for (int bit = 0; bit < 8; ++bit) {
                    crc = (crc & 1U) != 0 ? (0xEDB88320U ^ (crc >> 1)) : (crc >> 1);
                }
                generated[i] = crc;
            }
            return generated;
        }();
        for (std::size_t i = 0; i < length; ++i) {
            state_ = table[(state_ ^ data[i]) & 0xFFU] ^ (state_ >> 8);
        }
    }

    uint32_t value() const { return state_ ^ 0xFFFFFFFFU; }
private:
    uint32_t state_ = 0xFFFFFFFFU;
};

inline uint32_t crc32_ieee(const uint8_t* data, std::size_t length) {
    Crc32Ieee crc;
    crc.update(data, length);
    return crc.value();
}

}  // namespace tilecheck
