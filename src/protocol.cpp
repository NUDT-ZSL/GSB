#include "tvstep/protocol.hpp"

#include <array>
#include <cstring>

namespace tvstep {
namespace {

std::uint32_t crc32_update(std::uint32_t crc, const std::uint8_t* data,
                           std::size_t size) {
  static const std::array<std::uint32_t, 256> table = [] {
    std::array<std::uint32_t, 256> values{};
    for (std::uint32_t i = 0; i < 256; ++i) {
      std::uint32_t value = i;
      for (int bit = 0; bit < 8; ++bit) {
        value = (value & 1U) != 0U ? (value >> 1U) ^ 0xEDB88320U
                                   : value >> 1U;
      }
      values[i] = value;
    }
    return values;
  }();

  for (std::size_t i = 0; i < size; ++i) {
    crc = table[(crc ^ data[i]) & 0xFFU] ^ (crc >> 8U);
  }
  return crc;
}

}  // namespace

std::uint32_t crc32_ieee(const void* data, std::size_t size,
                         std::uint32_t seed) {
  return crc32_raw_finalize(crc32_raw_update(
      seed ^ 0xFFFFFFFFU, data, size));
}

std::uint32_t crc32_ieee(std::string_view data, std::uint32_t seed) {
  return crc32_ieee(data.data(), data.size(), seed);
}

std::uint32_t crc32_raw_update(std::uint32_t state, const void* data,
                               std::size_t size) {
  return crc32_update(state, static_cast<const std::uint8_t*>(data), size);
}

std::uint32_t crc32_raw_begin() {
  return 0xFFFFFFFFU;
}

std::uint32_t crc32_raw_finalize(std::uint32_t state) {
  return state ^ 0xFFFFFFFFU;
}

std::uint16_t read_u16(const std::uint8_t* data) {
  return static_cast<std::uint16_t>(data[0]) |
         static_cast<std::uint16_t>(static_cast<std::uint16_t>(data[1]) << 8U);
}

std::uint32_t read_u32(const std::uint8_t* data) {
  return static_cast<std::uint32_t>(data[0]) |
         (static_cast<std::uint32_t>(data[1]) << 8U) |
         (static_cast<std::uint32_t>(data[2]) << 16U) |
         (static_cast<std::uint32_t>(data[3]) << 24U);
}

std::uint64_t read_u64(const std::uint8_t* data) {
  std::uint64_t value = 0;
  for (int i = 7; i >= 0; --i) {
    value = (value << 8U) | static_cast<std::uint64_t>(data[i]);
  }
  return value;
}

std::int32_t read_i32(const std::uint8_t* data) {
  return static_cast<std::int32_t>(read_u32(data));
}

void write_u16(std::uint8_t* data, std::uint16_t value) {
  data[0] = static_cast<std::uint8_t>(value & 0xFFU);
  data[1] = static_cast<std::uint8_t>((value >> 8U) & 0xFFU);
}

void write_u32(std::uint8_t* data, std::uint32_t value) {
  for (int i = 0; i < 4; ++i) {
    data[i] = static_cast<std::uint8_t>((value >> (8U * i)) & 0xFFU);
  }
}

void write_u64(std::uint8_t* data, std::uint64_t value) {
  for (int i = 0; i < 8; ++i) {
    data[i] = static_cast<std::uint8_t>((value >> (8U * i)) & 0xFFU);
  }
}

void write_i32(std::uint8_t* data, std::int32_t value) {
  write_u32(data, static_cast<std::uint32_t>(value));
}

std::string param_field_name(ParamField field) {
  switch (field) {
    case ParamField::load_rate:
      return "load_rate";
    case ParamField::vacuum:
      return "vacuum";
    case ParamField::temperature:
      return "temperature";
    case ParamField::hold_duration:
      return "hold_duration";
  }
  return "unknown";
}

}  // namespace tvstep
