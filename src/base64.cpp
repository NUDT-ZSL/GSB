#include "aerowx/base64.hpp"

#include <array>

namespace aerowx {
namespace {

constexpr std::string_view kAlphabet =
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";

}

std::string base64_encode(std::string_view bytes) {
    std::string out;
    out.reserve((bytes.size() + 2U) / 3U * 4U);
    std::size_t i = 0;
    while (i + 3U <= bytes.size()) {
        const std::uint32_t block =
            (static_cast<std::uint32_t>(static_cast<unsigned char>(bytes[i])) << 16U) |
            (static_cast<std::uint32_t>(static_cast<unsigned char>(bytes[i + 1U])) << 8U) |
            static_cast<std::uint32_t>(static_cast<unsigned char>(bytes[i + 2U]));
        out.push_back(kAlphabet[(block >> 18U) & 0x3FU]);
        out.push_back(kAlphabet[(block >> 12U) & 0x3FU]);
        out.push_back(kAlphabet[(block >> 6U) & 0x3FU]);
        out.push_back(kAlphabet[block & 0x3FU]);
        i += 3U;
    }

    if (i < bytes.size()) {
        const std::uint32_t b0 =
            static_cast<std::uint32_t>(static_cast<unsigned char>(bytes[i]));
        const std::uint32_t b1 = (i + 1U < bytes.size())
            ? static_cast<std::uint32_t>(static_cast<unsigned char>(bytes[i + 1U]))
            : 0U;
        const std::uint32_t block = (b0 << 16U) | (b1 << 8U);
        out.push_back(kAlphabet[(block >> 18U) & 0x3FU]);
        out.push_back(kAlphabet[(block >> 12U) & 0x3FU]);
        if (i + 1U < bytes.size()) {
            out.push_back(kAlphabet[(block >> 6U) & 0x3FU]);
            out.push_back('=');
        } else {
            out.push_back('=');
            out.push_back('=');
        }
    }
    return out;
}

bool base64_decode(std::string_view text, std::string& out) {
    if (text.size() % 4U != 0U) {
        return false;
    }

    std::array<int, 256> table{};
    table.fill(-1);
    for (std::size_t i = 0; i < kAlphabet.size(); ++i) {
        table[static_cast<unsigned char>(kAlphabet[i])] = static_cast<int>(i);
    }

    out.clear();
    out.reserve(text.size() / 4U * 3U);
    for (std::size_t i = 0; i < text.size(); i += 4U) {
        std::uint32_t block = 0;
        int pad = 0;
        for (std::size_t j = 0; j < 4U; ++j) {
            const char c = text[i + j];
            if (c == '=') {
                if (j < 2U) {
                    return false;
                }
                ++pad;
                block <<= 6U;
                continue;
            }
            const int value = table[static_cast<unsigned char>(c)];
            if (value < 0) {
                return false;
            }
            block = (block << 6U) | static_cast<std::uint32_t>(value);
        }
        if (pad > 2) {
            return false;
        }
        out.push_back(static_cast<char>((block >> 16U) & 0xFFU));
        if (pad < 2) {
            out.push_back(static_cast<char>((block >> 8U) & 0xFFU));
        }
        if (pad < 1) {
            out.push_back(static_cast<char>(block & 0xFFU));
        }
    }
    return true;
}

} // namespace aerowx
