#include "gsb/attribution.hpp"

#include <algorithm>
#include <fstream>
#include <sstream>
#include <stdexcept>

namespace gsb {

std::string CanonicalChecksum::Hex() const { return ChecksumHex(hash_); }

std::string HexEncode(std::span<const uint8_t> bytes) {
  static constexpr char kDigits[] = "0123456789abcdef";
  std::string out;
  out.resize(bytes.size() * 2);
  for (size_t i = 0; i < bytes.size(); ++i) {
    out[2 * i] = kDigits[bytes[i] >> 4];
    out[2 * i + 1] = kDigits[bytes[i] & 0x0f];
  }
  return out;
}

std::string HexEncode(std::string_view bytes) {
  return HexEncode(std::span<const uint8_t>(
      reinterpret_cast<const uint8_t*>(bytes.data()), bytes.size()));
}

std::string ChecksumHex(uint64_t value) {
  static constexpr char kDigits[] = "0123456789abcdef";
  std::string out(16, '0');
  for (int i = 0; i < 16; ++i) {
    out[15 - i] = kDigits[(value >> (4 * i)) & 0x0f];
  }
  return out;
}

void WriteAttributionTsv(const std::string& path,
                         std::vector<AttributionRecord> records) {
  std::sort(records.begin(), records.end(),
            [](const AttributionRecord& a, const AttributionRecord& b) {
              return a.seq < b.seq;
            });

  std::ofstream out(path, std::ios::binary | std::ios::trunc);
  if (!out) throw std::runtime_error("cannot open TSV for writing: " + path);
  out << "seq\toffset\tframe_len\tcategory\tbatch\tspectrum\ttimestamp_ns\t"
         "weight_g\tnote_hex\n";
  for (const AttributionRecord& r : records) {
    out << r.seq << '\t'
        << r.offset << '\t'
        << r.frame_len << '\t'
        << r.category << '\t' << r.batch << '\t' << r.spectrum << '\t'
        << r.timestamp_ns << '\t' << r.weight_g << '\t'
        << HexEncode(r.note) << '\n';
  }
  if (!out) throw std::runtime_error("failed writing TSV: " + path);
}

std::vector<std::pair<std::string, std::string>> ReadKeysFile(const std::string& path) {
  std::ifstream in(path);
  if (!in) throw std::runtime_error("cannot open keys file: " + path);
  std::vector<std::pair<std::string, std::string>> keys;
  std::string line;
  while (std::getline(in, line)) {
    if (!line.empty() && line.back() == '\r') line.pop_back();
    if (line.empty() || line[0] == '#') continue;
    const size_t tab = line.find('\t');
    if (tab == std::string::npos) continue;
    keys.emplace_back(line.substr(0, tab), line.substr(tab + 1));
  }
  return keys;
}

std::vector<uint8_t> ReadFileBytes(const std::string& path) {
  std::ifstream in(path, std::ios::binary);
  if (!in) throw std::runtime_error("cannot open input file: " + path);
  std::vector<uint8_t> data;
    in.seekg(0, std::ios::end);
  const std::streamoff size = in.tellg();
  in.seekg(0, std::ios::beg);
  if (size < 0) throw std::runtime_error("cannot size input file: " + path);
  data.resize(static_cast<size_t>(size));
  if (size > 0 && !in.read(reinterpret_cast<char*>(data.data()), size)) {
    throw std::runtime_error("failed reading input file: " + path);
  }
  return data;
}

int64_t ReadPeakRssKb() {
  std::ifstream status("/proc/self/status");
  if (!status) return -1;
  std::string line;
  while (std::getline(status, line)) {
    constexpr std::string_view kPrefix = "VmHWM:";
    if (line.size() >= kPrefix.size() &&
        line.compare(0, kPrefix.size(), kPrefix) == 0) {
      std::istringstream iss(line.substr(kPrefix.size()));
      int64_t value = -1;
      iss >> value;
      return value;
    }
  }
  return -1;
}

}  // namespace gsb
