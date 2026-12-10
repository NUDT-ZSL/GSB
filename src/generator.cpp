#include "segmentledger/generator.hpp"

#include "segmentledger/model.hpp"

#include <algorithm>
#include <array>
#include <filesystem>
#include <fstream>
#include <random>
#include <sstream>
#include <string>
#include <vector>

namespace segmentledger {

namespace fs = std::filesystem;

namespace {

uint64_t SplitMix64(uint64_t state) {
  uint64_t z = state + 0x9e3779b97f4a7c15ULL;
  z = (z ^ (z >> 30)) * 0xbf58476d1ce4e5b9ULL;
  z = (z ^ (z >> 27)) * 0x94d049bb133111ebULL;
  return z ^ (z >> 31);
}

struct SegmentSpec {
  uint32_t code;
  std::string name;
  std::string kind;
};

struct ManifestEntry {
  std::string id;
  std::string path;
  uint64_t records;
};

void WriteBinaryRecords(const fs::path& path, const std::vector<Record>& records) {
  EnsureParentDirectory(path.string());
  std::ofstream output(path, std::ios::binary | std::ios::trunc);
  if (!output) throw SegmentLedgerError("GEN_WRITE_FAILED", "cannot write " + path.string());
  std::array<uint8_t, kRecordSize> bytes{};
  for (const Record& record : records) {
    EncodeRecord(record, bytes.data());
    output.write(reinterpret_cast<const char*>(bytes.data()),
                 static_cast<std::streamsize>(bytes.size()));
  }
  if (!output) throw SegmentLedgerError("GEN_WRITE_FAILED", "failed writing " + path.string());
}

void WriteDeclaration(const fs::path& path, const std::string& set_id,
                      const std::vector<SegmentSpec>& segments,
                      const std::string& sort_rule, const std::vector<size_t>& order) {
  std::ostringstream out;
  out << "{\n"
      << "  \"schema\": \"segment-ledger-declaration/v1\",\n"
      << "  \"batch_set_id\": \"" << JsonEscape(set_id) << "\",\n"
      << "  \"record_format\": \"SLR1\",\n"
      << "  \"record_size\": " << kRecordSize << ",\n"
      << "  \"byte_order\": \"little-endian\",\n"
      << "  \"load_scale\": 1000,\n"
      << "  \"sort_rule\": \"" << JsonEscape(sort_rule) << "\",\n"
      << "  \"segments\": [\n";
  for (size_t i = 0; i < order.size(); ++i) {
    const SegmentSpec& segment = segments[order[i]];
    out << "    {\"code\": " << segment.code << ", \"name\": \"" << JsonEscape(segment.name)
        << "\", \"kind\": \"" << JsonEscape(segment.kind) << "\"}";
    out << (i + 1 == order.size() ? "\n" : ",\n");
  }
  out << "  ]\n}\n";
  WriteFileAtomic(path.string(), out.str());
}

void WriteManifest(const fs::path& path, const std::string& set_id,
                   const std::string& declaration_relative,
                   const std::vector<ManifestEntry>& entries) {
  std::ostringstream out;
  out << "{\n"
      << "  \"schema\": \"segment-ledger-manifest/v1\",\n"
      << "  \"batch_set_id\": \"" << JsonEscape(set_id) << "\",\n"
      << "  \"declaration\": \"" << JsonEscape(declaration_relative) << "\",\n"
      << "  \"batches\": [\n";
  for (size_t i = 0; i < entries.size(); ++i) {
    const ManifestEntry& entry = entries[i];
    out << "    {\"id\": \"" << JsonEscape(entry.id) << "\", \"path\": \""
        << JsonEscape(entry.path) << "\", \"records\": " << entry.records << '}';
    out << (i + 1 == entries.size() ? "\n" : ",\n");
  }
  out << "  ]\n}\n";
  WriteFileAtomic(path.string(), out.str());
}

Record MakeRecord(uint32_t code, uint64_t salt, int64_t load_milli = 0, bool explicit_load = false) {
  uint64_t hash = SplitMix64(salt);
  Record record;
  record.ply_id = 10'000U + static_cast<uint32_t>(hash % 24);
  record.channel = static_cast<uint16_t>(1 + (hash >> 8) % 8);
  record.step_no = static_cast<uint16_t>(1 + (hash >> 16) % 200);
  record.load_milli = explicit_load ? load_milli
                                    : static_cast<int64_t>(hash % 20'000'001ULL) - 10'000'000;
  record.segment_code = code;
  record.reserved = 0;
  return record;
}

std::vector<SegmentSpec> MainSegments() {
  std::vector<SegmentSpec> segments;
  segments.reserve(48);
  for (uint32_t i = 0; i < 48; ++i) {
    uint32_t code = 4100U + i;
    std::string name;
    std::string kind = "normal";
    if (i == 0) {
      name = "EMPTY-LAM-00";
      kind = "declared_empty";
    } else if (i == 1) {
      name = "EMPTY-LAM-01";
      kind = "declared_empty";
    } else if (i == 2) {
      name = "SOLO-LAM-02";
      kind = "single_record";
    } else if (i == 3) {
      name = "SOLO-LAM-03";
      kind = "single_record";
    } else if (i == 4) {
      name = "CROSS-GAP-A";
      kind = "cross_batch_disconnect";
    } else if (i == 5) {
      name = "CROSS-GAP-B";
      kind = "cross_batch_disconnect";
    } else {
      char buffer[32];
      std::snprintf(buffer, sizeof(buffer), "NORMAL-LAM-%02u", i);
      name = buffer;
    }
    segments.push_back({code, name, kind});
  }
  return segments;
}

void ShuffleRecords(std::vector<Record>& records, uint64_t seed) {
  for (size_t i = records.size(); i > 1; --i) {
    uint64_t hash = SplitMix64(seed + i * 0x9e3779b97f4a7c15ULL);
    size_t j = static_cast<size_t>(hash % i);
    std::swap(records[i - 1], records[j]);
  }
}

void GenerateScaleDataset(const fs::path& root, const std::string& name, uint64_t records_total,
                          uint64_t batch_count, uint64_t seed, const std::string& set_id) {
  fs::path directory = root / name;
  fs::create_directories(directory / "batches");
  fs::create_directories(directory / "declarations");
  std::vector<SegmentSpec> segments = MainSegments();
  std::vector<size_t> identity(segments.size());
  for (size_t i = 0; i < identity.size(); ++i) identity[i] = i;
  WriteDeclaration(directory / "declaration.json", set_id, segments, "declaration", identity);

  std::vector<size_t> reversed = identity;
  std::reverse(reversed.begin(), reversed.end());
  WriteDeclaration(directory / "declarations" / "declaration_reversed.json", set_id, segments,
                    "declaration", reversed);
  std::vector<size_t> shuffled = identity;
  std::shuffle(shuffled.begin(), shuffled.end(),
               std::mt19937_64(seed ^ 0x123456789abcdef0ULL));
  WriteDeclaration(directory / "declarations" / "declaration_shuffled.json", set_id, segments,
                    "declaration", shuffled);
  std::vector<size_t> by_code = identity;
  std::sort(by_code.begin(), by_code.end(), [&](size_t left, size_t right) {
    return segments[left].code < segments[right].code;
  });
  WriteDeclaration(directory / "declarations" / "declaration_code_asc.json", set_id, segments,
                    "code_asc", by_code);

  const uint64_t per_batch = records_total / batch_count;
  std::vector<ManifestEntry> manifest_entries;
  fs::path whole_path = directory / "whole.bin";
  std::ofstream whole(whole_path, std::ios::binary | std::ios::trunc);
  if (!whole) throw SegmentLedgerError("GEN_WRITE_FAILED", "cannot create whole.bin");

  for (uint64_t batch = 0; batch < batch_count; ++batch) {
    std::vector<Record> records;
    records.reserve(static_cast<size_t>(per_batch));
    for (uint64_t slot = 0; slot < per_batch; ++slot) {
      uint32_t code_index = 6U + static_cast<uint32_t>(SplitMix64(seed + batch * 1000003ULL + slot) % 42);
      uint32_t code = segments[code_index].code;
      int64_t forced_load = 0;
      bool forced = false;

      if (batch == 0 && slot == 0) {
        code = segments[4].code;
        forced_load = 1'234'567;
        forced = true;
      } else if (batch == 0 && slot == 1) {
        code = segments[2].code;
        forced_load = 500;
        forced = true;
      } else if (batch == 1 && slot == 0) {
        code = segments[5].code;
        forced_load = 2'000;
        forced = true;
      } else if (batch == 2 && slot == 2) {
        code = segments[3].code;
        forced_load = -250;
        forced = true;
      } else if (batch == batch_count / 2 && slot == 3) {
        code = segments[4].code;
        forced_load = 3'000;
        forced = true;
      } else if (batch == batch_count - 2 && slot == 4) {
        code = segments[5].code;
        forced_load = 4'000;
        forced = true;
      }

      Record record = MakeRecord(code, seed + batch * 1000003ULL + slot * 97ULL + 17ULL,
                                 forced_load, forced);
      records.push_back(record);
    }
    ShuffleRecords(records, seed + batch * 7919ULL);

    char batch_name[32];
    std::snprintf(batch_name, sizeof(batch_name), "batch_%06llu.bin",
                  static_cast<unsigned long long>(batch));
    fs::path batch_relative = fs::path("batches") / batch_name;
    fs::path batch_path = directory / batch_relative;
    WriteBinaryRecords(batch_path, records);

    std::array<uint8_t, kRecordSize> bytes{};
    for (const Record& record : records) {
      EncodeRecord(record, bytes.data());
      whole.write(reinterpret_cast<const char*>(bytes.data()), static_cast<std::streamsize>(bytes.size()));
    }
    manifest_entries.push_back({"B" + std::to_string(batch), batch_relative.string(), records.size()});
  }
  whole.close();

  WriteManifest(directory / "manifest_continuous.json", set_id, "declaration.json",
                manifest_entries);
  std::vector<ManifestEntry> whole_manifest{{"WHOLE", "whole.bin", records_total}};
  WriteManifest(directory / "manifest_whole.json", set_id, "declaration.json", whole_manifest);
}

void GenerateDeterminismDataset(const fs::path& root, uint64_t seed) {
  fs::path directory = root / "determinism_30k";
  fs::create_directories(directory / "cuts");
  fs::create_directories(directory / "declarations");
  std::vector<SegmentSpec> segments = MainSegments();
  WriteDeclaration(directory / "declaration.json", "CSB-DETERMINISM-30K", segments,
                   "declaration", [&] {
                     std::vector<size_t> order(segments.size());
                     for (size_t i = 0; i < order.size(); ++i) order[i] = i;
                     return order;
                   }());

  const uint64_t total = 30'720;
  std::vector<Record> base;
  base.reserve(static_cast<size_t>(total));
  const std::vector<std::pair<uint64_t, uint32_t>> special_codes = {
      {37, 2}, {15000, 3}, {53, 4}, {10007, 4}, {20003, 4}, {5001, 5}, {25007, 5}};
  const std::vector<std::pair<uint64_t, int64_t>> special_loads = {
      {37, 500},   {15000, -250}, {53, 1000}, {10007, 2000},
      {20003, 3000}, {5001, 1500}, {25007, 2500}};
  for (uint64_t i = 0; i < total; ++i) {
    uint32_t code_index = 6U + static_cast<uint32_t>(SplitMix64(seed + i * 131ULL) % 42);
    int64_t forced_load = 0;
    bool forced = false;
    for (const auto& [position, code_index_special] : special_codes) {
      if (position == i) code_index = code_index_special;
    }
    for (const auto& [position, load] : special_loads) {
      if (position == i) {
        forced_load = load;
        forced = true;
      }
    }
    base.push_back(MakeRecord(segments[code_index].code, seed + i * 97ULL + 5,
                              forced_load, forced));
  }
  WriteBinaryRecords(directory / "base_records.bin", base);

  auto write_cut = [&](const std::string& name, const std::vector<size_t>& boundaries) {
    fs::path cut_dir = directory / "cuts" / name;
    fs::create_directories(cut_dir / "batches");
    std::vector<ManifestEntry> entries;
    for (size_t b = 0; b + 1 < boundaries.size(); ++b) {
      size_t start = boundaries[b];
      size_t end = boundaries[b + 1];
      std::vector<Record> slice(base.begin() + static_cast<std::ptrdiff_t>(start),
                                base.begin() + static_cast<std::ptrdiff_t>(end));
      char batch_name[32];
      std::snprintf(batch_name, sizeof(batch_name), "batch_%06zu.bin", b);
      std::string relative = (fs::path("batches") / batch_name).string();
      WriteBinaryRecords(cut_dir / relative, slice);
      entries.push_back({name + "-B" + std::to_string(b), relative, slice.size()});
    }
    WriteManifest(cut_dir / "manifest.json", "CSB-DETERMINISM-30K", "../../declaration.json",
                  entries);
  };

  std::vector<size_t> equal_1024{0};
  for (size_t pos = 1024; pos < total; pos += 1024) equal_1024.push_back(pos);
  equal_1024.push_back(static_cast<size_t>(total));
  write_cut("equal_1024", equal_1024);

  std::vector<size_t> fine_256{0};
  for (size_t pos = 256; pos < total; pos += 256) fine_256.push_back(pos);
  fine_256.push_back(static_cast<size_t>(total));
  write_cut("fine_256", fine_256);

  std::vector<size_t> irregular{0};
  size_t position = 0;
  uint64_t rng_state = seed ^ 0x7777aaaa55553333ULL;
  while (position < total) {
    rng_state = SplitMix64(rng_state);
    size_t step = 257 + static_cast<size_t>(rng_state % 1792);
    if (position + step >= total) {
      irregular.push_back(static_cast<size_t>(total));
      break;
    }
    position += step;
    irregular.push_back(position);
  }
  write_cut("irregular", irregular);

  std::vector<size_t> special_boundary{0, static_cast<size_t>(total)};
  for (const auto& [special_position, unused_code] : special_codes) {
    if (special_position > 0 && special_position < total) special_boundary.push_back(special_position);
    if (special_position + 1 < total) special_boundary.push_back(special_position + 1);
  }
  for (size_t pos = 512; pos < total; pos += 1024) special_boundary.push_back(pos);
  std::sort(special_boundary.begin(), special_boundary.end());
  special_boundary.erase(std::unique(special_boundary.begin(), special_boundary.end()),
                        special_boundary.end());
  write_cut("special_boundary", special_boundary);

  std::vector<size_t> identity(segments.size());
  for (size_t i = 0; i < identity.size(); ++i) identity[i] = i;
  std::vector<size_t> reversed = identity;
  std::reverse(reversed.begin(), reversed.end());
  WriteDeclaration(directory / "declarations" / "declaration_reversed.json",
                    "CSB-DETERMINISM-30K", segments, "declaration", reversed);
  std::vector<size_t> shuffled = identity;
  std::mt19937_64 rng(seed ^ 0x0ddba11);
  std::shuffle(shuffled.begin(), shuffled.end(), rng);
  WriteDeclaration(directory / "declarations" / "declaration_shuffled.json",
                    "CSB-DETERMINISM-30K", segments, "declaration", shuffled);
  std::vector<size_t> code_order = identity;
  std::sort(code_order.begin(), code_order.end(), [&](size_t left, size_t right) {
    return segments[left].code < segments[right].code;
  });
  WriteDeclaration(directory / "declarations" / "declaration_code_asc.json",
                    "CSB-DETERMINISM-30K", segments, "code_asc", code_order);
}

void GenerateEdgeDataset(const fs::path& root) {
  fs::path directory = root / "edge";
  fs::create_directories(directory / "cross_batch" / "batches");
  std::vector<SegmentSpec> segments = {
      {9001, "EMPTY-EDGE-A", "declared_empty"},
      {9002, "EMPTY-EDGE-B", "declared_empty"},
      {9003, "SOLO-EDGE", "single_record"},
      {9004, "CROSS-EDGE", "cross_batch_disconnect"},
      {9005, "NORMAL-EDGE", "normal"},
  };
  std::vector<size_t> order = {0, 1, 2, 3, 4};
  WriteDeclaration(directory / "declaration.json", "CSB-EDGE", segments, "declaration", order);

  auto explicit_record = [](uint32_t code, uint32_t ply, uint16_t channel, uint16_t step,
                            int64_t load) {
    Record record = MakeRecord(code, 1, load, true);
    record.ply_id = ply;
    record.channel = channel;
    record.step_no = step;
    return record;
  };

  std::vector<std::vector<Record>> batches = {
      {
          explicit_record(9004, 101, 1, 1, 1'000),
          explicit_record(9005, 102, 2, 2, 1'000),
          explicit_record(9003, 103, 3, 3, 500),
          explicit_record(9005, 104, 1, 4, 2'000),
      },
      {
          explicit_record(9005, 105, 4, 5, 4'000),
          explicit_record(9005, 106, 2, 6, -750),
      },
      {
          explicit_record(9004, 107, 5, 7, 3'000),
          explicit_record(9005, 108, 3, 8, 600),
      },
      {
          explicit_record(9005, 109, 6, 9, 1'250),
      },
  };

  std::vector<ManifestEntry> entries;
  std::vector<Record> all;
  for (size_t b = 0; b < batches.size(); ++b) {
    char name[32];
    std::snprintf(name, sizeof(name), "batch_%06zu.bin", b);
    std::string relative = (fs::path("batches") / name).string();
    WriteBinaryRecords(directory / "cross_batch" / relative, batches[b]);
    entries.push_back({"EDGE-B" + std::to_string(b), relative, batches[b].size()});
    all.insert(all.end(), batches[b].begin(), batches[b].end());
  }
  WriteManifest(directory / "cross_batch" / "manifest.json", "CSB-EDGE",
                "../declaration.json", entries);
  WriteBinaryRecords(directory / "all_records.bin", all);
  WriteManifest(directory / "manifest_whole.json", "CSB-EDGE", "declaration.json",
                {{"EDGE-WHOLE", "all_records.bin", all.size()}});
}

}  // namespace

void GenerateCorpus(const std::string& output_directory, uint64_t seed) {
  fs::path root(output_directory);
  fs::create_directories(root);
  GenerateEdgeDataset(root);
  GenerateScaleDataset(root, "scale_4k", 4'096, 16, seed + 101, "CSB-SCALE-4K");
  GenerateScaleDataset(root, "scale_300k", 307'200, 1'200, seed + 202, "CSB-SCALE-300K");
  GenerateDeterminismDataset(root, seed + 303);
}

}  // namespace segmentledger
