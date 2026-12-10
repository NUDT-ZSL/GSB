#ifndef GS_SHA256_HPP
#define GS_SHA256_HPP

#include <cstdint>
#include <string>
#include <string_view>

namespace gsk {

class Sha256 {
public:
    void update(const void* data, std::size_t size);
    void update(std::string_view text) { update(text.data(), text.size()); }
    std::string finish_hex();

private:
    void transform(const std::uint8_t* block);

    std::uint32_t state_[8] = {0x6a09e667U, 0xbb67ae85U, 0x3c6ef372U, 0xa54ff53aU,
                               0x510e527fU, 0x9b05688cU, 0x1f83d9abU, 0x5be0cd19U};
    std::uint8_t buffer_[64]{};
    std::uint64_t total_bytes_ = 0;
    std::size_t buffer_size_ = 0;
};

std::string sha256_file(const std::string& path);

} // namespace gsk

#endif
