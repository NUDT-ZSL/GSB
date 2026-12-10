#pragma once

#include <cstddef>
#include <cstdint>
#include <string>
#include <string_view>

namespace tvstep {

constexpr std::uint32_t kRecordMagic = 0x31525654U;  // "TVR1"
constexpr std::uint32_t kTrailerMagic = 0x31455654U; // "TVE1"
constexpr std::uint16_t kProtocolVersion = 1;
constexpr std::uint16_t kHeaderSize = 64;
constexpr std::uint16_t kCoreSize = 16;
constexpr std::uint16_t kTrailerSize = 8;
constexpr std::size_t kMaxExtensionFields = 65535;

enum class ParamField : std::uint8_t {
  load_rate = 0,
  vacuum = 1,
  temperature = 2,
  hold_duration = 3,
};

constexpr std::uint32_t kParamLoadRate = 1U << 0;
constexpr std::uint32_t kParamVacuum = 1U << 1;
constexpr std::uint32_t kParamTemperature = 1U << 2;
constexpr std::uint32_t kParamHoldDuration = 1U << 3;
constexpr std::uint32_t kParamAll = kParamLoadRate | kParamVacuum |
                                    kParamTemperature | kParamHoldDuration;

enum class ExtensionType : std::uint8_t {
  u32 = 1,
  i32 = 2,
  text = 3,
  u64 = 4,
};

struct ExtensionField {
  std::uint8_t field_id = 0;
  ExtensionType type = ExtensionType::text;
  std::uint16_t reserved = 0;
  std::uint32_t length = 0;
  std::uint64_t unsigned_value = 0;
  std::int64_t signed_value = 0;
  std::string text;
};

std::uint32_t crc32_ieee(const void* data, std::size_t size,
                         std::uint32_t seed = 0);
std::uint32_t crc32_ieee(std::string_view data,
                         std::uint32_t seed = 0);
std::uint32_t crc32_raw_update(std::uint32_t state, const void* data,
                               std::size_t size);
std::uint32_t crc32_raw_begin();
std::uint32_t crc32_raw_finalize(std::uint32_t state);

std::uint32_t read_u32(const std::uint8_t* data);
std::uint64_t read_u64(const std::uint8_t* data);
std::uint16_t read_u16(const std::uint8_t* data);
std::int32_t read_i32(const std::uint8_t* data);

void write_u16(std::uint8_t* data, std::uint16_t value);
void write_u32(std::uint8_t* data, std::uint32_t value);
void write_u64(std::uint8_t* data, std::uint64_t value);
void write_i32(std::uint8_t* data, std::int32_t value);

std::string param_field_name(ParamField field);

}  // namespace tvstep
