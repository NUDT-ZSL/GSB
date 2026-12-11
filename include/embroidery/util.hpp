#pragma once

#include <cstdint>
#include <string>
#include <string_view>
#include <vector>

namespace embroidery {

std::string ReadFileToString(const std::string& path);
std::vector<uint8_t> ReadFileBytes(const std::string& path);
void WriteFileAtomic(const std::string& path, const std::string& contents);

uint64_t NowNanoseconds();
int64_t ReadPeakRssKib();

uint16_t LoadLittleEndian16(const uint8_t* pointer);
uint32_t LoadLittleEndian32(const uint8_t* pointer);
uint64_t LoadLittleEndian64(const uint8_t* pointer);

std::string Trim(std::string_view text);
std::vector<std::string> SplitLines(const std::string& text);
std::vector<std::string> SplitDelimited(const std::string& text, char delimiter);
std::string JsonEscape(std::string_view text);
std::string FormatLongDouble(long double value);

bool StartsWith(std::string_view text, std::string_view prefix);
std::string ToLowerAscii(std::string text);

}  // namespace embroidery
