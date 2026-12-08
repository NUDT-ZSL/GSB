// Fixed-seed GSF1 sorting-frame stream generator.
//
// Produces, for a configurable tier:
//   frames.bin      - the binary frame stream (the only input to benchmarks)
//   reference.tsv   - whole-block per-frame ground-truth attribution (seq,
//                     offset, length, category, batch, spectrum, timestamp,
//                     weight_g, note_hex) generated directly from the same
//                     in-memory frame specs
//   summary.tsv     - per-category frame count and integer-gram weight sum
//   keys.txt        - sorted distinct (category, batch) query keys
//   manifest.json   - configuration and measured size statistics
//
// The generator is deterministic for (seed, frames, avg_frame_bytes, fps,
// concurrency): the same arguments always yield byte-identical files.
#include <algorithm>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <iterator>
#include <map>
#include <set>
#include <sstream>
#include <stdexcept>
#include <ctime>
#include <string>
#include <vector>

#include "gsb/attribution.hpp"
#include "gsb/format.hpp"

namespace fs = std::filesystem;
using namespace gsb;

namespace {

struct SplitMix64 {
  uint64_t state;
  explicit SplitMix64(uint64_t seed) : state(seed + 0x9e3779b97f4a7c15ULL) {}

  uint64_t Next() {
    uint64_t z = (state += 0x9e3779b97f4a7c15ULL);
    z = (z ^ (z >> 30)) * 0xbf58476d1ce4e5b9ULL;
    z = (z ^ (z >> 27)) * 0x94d049bb133111ebULL;
    return z ^ (z >> 31);
  }

  uint64_t Uniform(uint64_t bound) { return bound == 0 ? 0 : Next() % bound; }

  double Unit() { return static_cast<double>(Next() >> 11) * (1.0 / 9007199254740992.0); }
};

struct CategoryDef {
  const char* code;
  int weight;
};

const CategoryDef kCategories[] = {
    {"PET", 20}, {"HDPE", 16}, {"PP", 15}, {"LDPE", 11}, {"PVC", 9},
    {"PS", 8},   {"ABS", 6},   {"PC", 5},  {"ALU", 4},   {"GLS", 3},
    {"PAP", 3},
};

const char* kSpectrumCodes[] = {"PASS",   "WARN",  "REJ",   "SIG-A", "SIG-B",
                               "OK-1",   "NR-2",  "NIR-7", "FLUOR", "QC-OK"};

const char* kNoteWords[] = {
    "LINE-A", "SORT-2", "SPECTRAL", "EDGE", "DAMAGE", "MOIST",  "METAL",
    "TRACER", "LAB",    "CHECK",    "RECYCLE", "BALE",  "FLAKE",  "PELLET",
    "COLOR",  "CONTAM", "HOLD",     "CALIB",   "DRIFT", "CLEAN",  "BIN",
    "SHIFT",  "DAY",    "NIGHT",    "OP-WANG", "OP-LI", "ZHOU",   "GRADE-A",
    "GRADE-B", "QC-PASS",
};

const char* kNoteSeparators[] = {" ", " | ", "; ", ", ", " / "};
const char kFillerAlphabet[] = "ABCDEFGHJKLMNPQRSTUVWXYZ0123456789";

std::string MakeNote(uint32_t length, SplitMix64& rng) {
  std::string note;
  note.reserve(length);
  if (length == 0) return note;
  if (length <= 8) {
    for (uint32_t i = 0; i < length; ++i) {
      note.push_back(kFillerAlphabet[rng.Uniform(sizeof(kFillerAlphabet) - 1)]);
    }
    return note;
  }
  while (note.size() < length) {
    if (!note.empty()) {
      const char* sep = kNoteSeparators[rng.Uniform(std::size(kNoteSeparators))];
      note += sep;
    }
    const char* word = kNoteWords[rng.Uniform(std::size(kNoteWords))];
    note += word;
    if (rng.Uniform(3) == 0) {
      note.push_back('-');
      note += std::to_string(rng.Uniform(99) + 1);
    }
  }
  if (note.size() > length) note.resize(length);
  return note;
}

struct Config {
  std::string out_dir;
  uint64_t seed = 20261209;
  uint64_t frames = 100000;
  double avg_frame_bytes = 128.0;
  uint32_t fps = 600;
  uint32_t concurrency = 8;
};

void Usage() {
  std::cerr << "usage: gsb-gen --out-dir DIR --seed N --frames N "
               "--avg-frame-bytes A --fps F --concurrency C\n";
}

bool ParseArgs(int argc, char** argv, Config& cfg) {
  for (int i = 1; i < argc; ++i) {
    std::string arg = argv[i];
    auto need = [&](const std::string& name) -> std::string {
      if (i + 1 >= argc) throw std::runtime_error("missing value for " + name);
      return argv[++i];
    };
    if (arg == "--out-dir") cfg.out_dir = need(arg);
    else if (arg == "--seed") cfg.seed = std::stoull(need(arg));
    else if (arg == "--frames") cfg.frames = std::stoull(need(arg));
    else if (arg == "--avg-frame-bytes") cfg.avg_frame_bytes = std::stod(need(arg));
    else if (arg == "--fps") cfg.fps = static_cast<uint32_t>(std::stoul(need(arg)));
    else if (arg == "--concurrency")
      cfg.concurrency = static_cast<uint32_t>(std::stoul(need(arg)));
    else if (arg == "--help" || arg == "-h") {
      Usage();
      return false;
    } else {
      throw std::runtime_error("unknown argument: " + arg);
    }
  }
  if (cfg.out_dir.empty()) throw std::runtime_error("--out-dir is required");
  if (cfg.frames > 20'000'000) throw std::runtime_error("frames too large");
  if (cfg.avg_frame_bytes < 40.0 || cfg.avg_frame_bytes > 8192.0)
    throw std::runtime_error("avg-frame-bytes out of supported range");
  if (cfg.fps < 1 || cfg.fps > 100000) throw std::runtime_error("fps out of range");
  if (cfg.concurrency < 1 || cfg.concurrency > 4096)
    throw std::runtime_error("concurrency out of range");
  return true;
}

std::string NowIso() {
  std::time_t now = std::time(nullptr);
  std::tm tm{};
  gmtime_r(&now, &tm);
  char buf[32];
  std::strftime(buf, sizeof(buf), "%Y-%m-%dT%H:%M:%SZ", &tm);
  return buf;
}

}  // namespace

int main(int argc, char** argv) {
  try {
    Config cfg;
    if (!ParseArgs(argc, argv, cfg)) return 0;

    fs::create_directories(cfg.out_dir);
    SplitMix64 rng(cfg.seed);

    constexpr uint64_t kBaseTsNs = 1796774400ULL * 1000000000ULL;  // 2026-12-09T00:00:00Z
    const uint32_t category_total_weight = [] {
      int sum = 0;
      for (const auto& c : kCategories) sum += c.weight;
      return static_cast<uint32_t>(sum);
    }();

    std::ofstream bin(fs::path(cfg.out_dir) / "frames.bin",
                      std::ios::binary | std::ios::trunc);
    std::ofstream ref(fs::path(cfg.out_dir) / "reference.tsv",
                      std::ios::binary | std::ios::trunc);
    std::ofstream summ(fs::path(cfg.out_dir) / "summary.tsv",
                       std::ios::binary | std::ios::trunc);
    std::ofstream keys(fs::path(cfg.out_dir) / "keys.txt",
                       std::ios::binary | std::ios::trunc);
    if (!bin || !ref || !summ || !keys) throw std::runtime_error("cannot open output files");

    ref << "seq\toffset\tframe_len\tcategory\tbatch\tspectrum\ttimestamp_ns\t"
           "weight_g\tnote_hex\n";
    summ << "category\tframe_count\tweight_g_sum\n";

    std::set<std::pair<std::string, std::string>> key_set;
    std::map<std::string, std::pair<uint64_t, int64_t>> category_agg;

    uint64_t total_bytes = 0;
    uint64_t total_note_bytes = 0;
    for (uint64_t seq = 0; seq < cfg.frames; ++seq) {
      const uint32_t pick = static_cast<uint32_t>(rng.Uniform(category_total_weight));
      uint32_t cumulative = 0;
      const char* category = kCategories[0].code;
      for (const auto& def : kCategories) {
        cumulative += static_cast<uint32_t>(def.weight);
        if (pick < cumulative) {
          category = def.code;
          break;
        }
      }

      const uint32_t lane = static_cast<uint32_t>(rng.Uniform(cfg.concurrency));
      char batch_buf[16];
      std::snprintf(batch_buf, sizeof(batch_buf), "B%04u", lane + 1);
      const std::string batch(batch_buf);

      const char* spectrum = kSpectrumCodes[rng.Uniform(std::size(kSpectrumCodes))];

      // Target mean note length from the configured mean frame size and the
      // expected fixed field footprint.
      const double fixed_estimate =
          static_cast<double>(fmt::kHeaderLen) + 3.0 + 5.0 + 4.7;
      const double note_mean_target = std::max(0.0, cfg.avg_frame_bytes - fixed_estimate);
      uint32_t note_len;
      if (note_mean_target < 1.0) {
        note_len = static_cast<uint32_t>(rng.Uniform(3));  // 0..2
      } else {
        const double factor = 0.5 + rng.Unit();  // 0.5x..1.5x
        note_len = static_cast<uint32_t>(note_mean_target * factor);
        note_len = std::min<uint32_t>(note_len, 60000);
      }
      const std::string note = MakeNote(note_len, rng);
      total_note_bytes += note.size();

      const uint64_t timestamp_ns =
          kBaseTsNs + (seq * 1000000000ULL) / static_cast<uint64_t>(cfg.fps);
      const int32_t weight_g = static_cast<int32_t>(200 + rng.Uniform(79801));

      fmt::FrameSpec spec;
      spec.seq = static_cast<uint32_t>(seq);
      spec.category = category;
      spec.batch = batch;
      spec.spectrum = spectrum;
      spec.note = note;
      spec.timestamp_ns = timestamp_ns;
      spec.weight_g = weight_g;
      std::vector<uint8_t> frame = fmt::EncodeFrame(spec);

      const uint64_t offset = total_bytes;
      bin.write(reinterpret_cast<const char*>(frame.data()),
                static_cast<std::streamsize>(frame.size()));

      ref << seq << '\t' << offset << '\t' << frame.size() << '\t' << category
          << '\t' << batch << '\t' << spectrum << '\t' << timestamp_ns << '\t'
          << weight_g << '\t' << HexEncode(note) << '\n';

      key_set.emplace(category, batch);
      auto& agg = category_agg[category];
      agg.first += 1;
      agg.second += weight_g;

      total_bytes += frame.size();
    }

    for (const auto& [category, agg] : category_agg) {
      summ << category << '\t' << agg.first << '\t' << agg.second << '\n';
    }
    for (const auto& [category, batch] : key_set) {
      keys << category << '\t' << batch << '\n';
    }

    bin.close();
    ref.close();
    summ.close();
    keys.close();

    const double actual_avg =
        cfg.frames == 0 ? 0.0 : static_cast<double>(total_bytes) / static_cast<double>(cfg.frames);
    const double avg_note = cfg.frames == 0 ? 0.0 : static_cast<double>(total_note_bytes) /
                                                          static_cast<double>(cfg.frames);

    std::ofstream manifest(fs::path(cfg.out_dir) / "manifest.json",
                            std::ios::binary | std::ios::trunc);
    manifest << "{\n"
             << "  \"format\": \"GSF1\",\n"
             << "  \"format_header_len\": " << fmt::kHeaderLen << ",\n"
             << "  \"generator\": \"gsb-gen\",\n"
             << "  \"generated_at_utc\": \"" << NowIso() << "\",\n"
             << "  \"seed\": " << cfg.seed << ",\n"
             << "  \"frames\": " << cfg.frames << ",\n"
             << "  \"avg_frame_bytes_target\": " << cfg.avg_frame_bytes << ",\n"
             << "  \"fps\": " << cfg.fps << ",\n"
             << "  \"batch_concurrency\": " << cfg.concurrency << ",\n"
             << "  \"distinct_keys\": " << key_set.size() << ",\n"
             << "  \"frame_bytes_total\": " << total_bytes << ",\n"
             << "  \"avg_frame_bytes_actual\": " << std::fixed << std::setprecision(3)
             << actual_avg << ",\n"
             << "  \"avg_note_bytes_actual\": " << avg_note << ",\n"
             << "  \"files\": {\n"
             << "    \"frames_bin\": \"frames.bin\",\n"
             << "    \"reference_tsv\": \"reference.tsv\",\n"
             << "    \"summary_tsv\": \"summary.tsv\",\n"
             << "    \"keys_txt\": \"keys.txt\",\n"
             << "    \"manifest_json\": \"manifest.json\"\n"
             << "  }\n"
             << "}\n";
    manifest.close();

    std::cout << "GEN_OK dir=" << cfg.out_dir << " frames=" << cfg.frames
              << " bytes=" << total_bytes << " avg=" << std::fixed
              << std::setprecision(2) << actual_avg << " keys=" << key_set.size()
              << " categories=" << category_agg.size() << '\n';
    return 0;
  } catch (const std::exception& e) {
    std::cerr << "gsb-gen failed: " << e.what() << '\n';
    return 1;
  }
}
