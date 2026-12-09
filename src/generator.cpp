#include "chunk_plan.hpp"

#include <algorithm>
#include <cstdio>
#include <cstdint>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <map>
#include <random>
#include <sstream>
#include <string>
#include <string_view>
#include <vector>

namespace fs = std::filesystem;
using fkplan::ChunkPlan;
using fkplan::ChunkRange;

namespace {

constexpr uint64_t kDefaultSeed = 20261209ULL;
constexpr uint32_t kRegularChunkBytes = 65536;

struct ScaleSpec {
  std::string name;
  uint64_t unique_facilities;
  uint32_t district_count;
  uint64_t duplicate_events;
};

struct FacilitySpec {
  std::string id;
  std::string district;
  std::string open_hours;
  uint64_t capacity;
  std::string status;
  std::string name;
  std::string payload;
};

struct CutAudit {
  uint64_t chunks = 0;
  uint64_t utf8_internal_boundaries = 0;
  uint64_t delimiter_adjacent_boundaries = 0;
  uint64_t forced_half_tag_boundaries = 0;
};

std::string json_quote(std::string_view value) {
  std::string result;
  result.reserve(value.size() + 2);
  result.push_back('"');
  for (unsigned char byte : value) {
    switch (byte) {
    case '"': result += "\\\""; break;
    case '\\': result += "\\\\"; break;
    case '\n': result += "\\n"; break;
    case '\r': result += "\\r"; break;
    case '\t': result += "\\t"; break;
    default:
      if (byte < 0x20) {
        char buffer[7];
        std::snprintf(buffer, sizeof(buffer), "\\u%04x", unsigned(byte));
        result += buffer;
      } else {
        result.push_back(static_cast<char>(byte));
      }
    }
  }
  result.push_back('"');
  return result;
}

void write_text_file(const fs::path &path, const std::string &contents) {
  fs::create_directories(path.parent_path());
  std::ofstream out(path, std::ios::binary | std::ios::trunc);
  if (!out) {
    throw std::runtime_error("cannot write " + path.string());
  }
  out.write(contents.data(), static_cast<std::streamsize>(contents.size()));
  if (!out) {
    throw std::runtime_error("write failed for " + path.string());
  }
}

std::string read_binary_file(const fs::path &path) {
  std::ifstream in(path, std::ios::binary);
  if (!in) {
    throw std::runtime_error("cannot read " + path.string());
  }
  std::ostringstream buffer;
  buffer << in.rdbuf();
  return buffer.str();
}

std::string district_name(uint32_t district_index) {
  static const char *bases[] = {
      "东城", "西城", "朝阳", "海淀", "丰台", "石景山",
      "通州", "昌平", "大兴", "顺义", "房山", "门头沟",
      "平谷", "怀柔", "密云", "延庆"};
  const uint32_t base = district_index % 16;
  const uint32_t group = district_index / 16;
  std::string name = bases[base];
  if (group == 0) {
    name += "辖区";
  } else {
    name += std::to_string(group + 1);
    name += "片区";
  }
  return name;
}

std::string make_hours(std::mt19937_64 &rng) {
  const uint32_t start_minutes =
      (7u + static_cast<uint32_t>(rng() % 3)) * 60u +
      (rng() % 2u) * 30u;
  const uint32_t duration_minutes = 8u * 60u + static_cast<uint32_t>(rng() % 241);
  const uint32_t end_minutes = start_minutes + duration_minutes;
  char buffer[16];
  std::snprintf(buffer, sizeof(buffer), "%02u:%02u-%02u:%02u",
                start_minutes / 60u, start_minutes % 60u,
                end_minutes / 60u, end_minutes % 60u);
  return buffer;
}

std::string make_status(std::mt19937_64 &rng) {
  const uint64_t bucket = rng() % 1000;
  if (bucket < 820) return "OPEN";
  if (bucket < 900) return "CLOSED";
  if (bucket < 960) return "MAINTENANCE";
  return "TEMP_CLOSED";
}

std::string make_name(uint64_t index, std::mt19937_64 &rng) {
  static const char *types[] = {
      "社区健身中心", "文化活动站", "养老照料中心", "便民服务站",
      "体育公园", "图书阅览室", "少儿活动中心", "康复服务驿站",
      "邻里中心", "多功能活动室"};
  std::string name = types[rng() % (sizeof(types) / sizeof(types[0]))];
  name += std::to_string(index);
  if (rng() % 5 == 0) {
    name += "·示范区";
  }
  return name;
}

FacilitySpec make_facility(uint64_t index, uint32_t district_count,
                           std::mt19937_64 &rng) {
  FacilitySpec facility;
  char id_buffer[32];
  std::snprintf(id_buffer, sizeof(id_buffer), "FAC-%06llu",
                static_cast<unsigned long long>(index + 1));
  facility.id = id_buffer;
  facility.district = district_name(static_cast<uint32_t>(rng() % district_count));
  facility.open_hours = make_hours(rng);
  static const uint64_t capacities[] = {40, 60, 80, 100, 120, 150, 200,
                                       240, 300, 500, 800, 1200};
  facility.capacity = capacities[rng() % (sizeof(capacities) / sizeof(capacities[0]))];
  facility.status = make_status(rng);
  facility.name = make_name(index + 1, rng);
  facility.payload = "FAC/1|ID=" + facility.id + "|D=" + facility.district +
                     "|H=" + facility.open_hours + "|C=" +
                     std::to_string(facility.capacity) + "|S=" + facility.status +
                     "|N=" + facility.name;
  return facility;
}

std::vector<uint32_t> lengths_from_cuts(uint64_t total,
                                       std::vector<uint64_t> cuts) {
  std::sort(cuts.begin(), cuts.end());
  cuts.erase(std::unique(cuts.begin(), cuts.end()), cuts.end());
  std::vector<uint32_t> lengths;
  uint64_t previous = 0;
  for (uint64_t cut : cuts) {
    if (cut == 0 || cut >= total || cut <= previous) {
      continue;
    }
    const uint64_t length = cut - previous;
    if (length > UINT32_MAX) {
      throw std::runtime_error("chunk length exceeds uint32");
    }
    lengths.push_back(static_cast<uint32_t>(length));
    previous = cut;
  }
  if (total > previous) {
    const uint64_t length = total - previous;
    if (length > UINT32_MAX) {
      throw std::runtime_error("final chunk length exceeds uint32");
    }
    lengths.push_back(static_cast<uint32_t>(length));
  }
  return lengths;
}

CutAudit audit_plan(const std::string &stream, const ChunkPlan &plan) {
  CutAudit audit;
  fkplan::for_each_chunk(plan, [&](const ChunkRange &range) {
    ++audit.chunks;
    if (range.offset == 0 || range.offset >= stream.size()) {
      return;
    }
    const unsigned char current =
        static_cast<unsigned char>(stream[range.offset]);
    const unsigned char previous =
        static_cast<unsigned char>(stream[range.offset - 1]);
    if ((current & 0xC0u) == 0x80u) {
      ++audit.utf8_internal_boundaries;
    }
    if (current == '|' || previous == '|' || current == '\n' ||
        previous == '\n') {
      ++audit.delimiter_adjacent_boundaries;
    }
  });
  return audit;
}

std::string field_span_json(const std::string &payload,
                            std::string_view label) {
  const size_t label_position = payload.find(label);
  if (label_position == std::string::npos) {
    return "null";
  }
  const size_t value_start = label_position + label.size();
  size_t value_end = payload.find('|', value_start);
  if (value_end == std::string::npos) {
    value_end = payload.size();
  }
  return "[" + std::to_string(value_start) + "," +
         std::to_string(value_end) + "]";
}

void write_records_index(const fs::path &path,
                         const std::vector<FacilitySpec> &specs,
                         const std::vector<uint64_t> &first_offsets) {
  std::string lines;
  lines.reserve(specs.size() * 220);
  for (size_t i = 0; i < specs.size(); ++i) {
    const FacilitySpec &facility = specs[i];
    lines += "{\"index\":" + std::to_string(i) +
             ",\"id\":" + json_quote(facility.id) +
             ",\"first_offset\":" + std::to_string(first_offsets[i]) +
             ",\"payload_length\":" + std::to_string(facility.payload.size()) +
             ",\"fields\":{\"id\":" + field_span_json(facility.payload, "ID=") +
             ",\"district\":" + field_span_json(facility.payload, "D=") +
             ",\"open_hours\":" + field_span_json(facility.payload, "H=") +
             ",\"capacity\":" + field_span_json(facility.payload, "C=") +
             ",\"status\":" + field_span_json(facility.payload, "S=") +
             ",\"name\":" + field_span_json(facility.payload, "N=") + "}}\n";
  }
  write_text_file(path, lines);
}

std::string build_ground_truth(const ScaleSpec &scale, uint64_t seed,
                               const std::vector<FacilitySpec> &specs,
                               uint64_t physical_records) {
  std::map<std::string, uint64_t> status_counts;
  std::map<std::string, std::pair<uint64_t, uint64_t>> district_all;
  std::map<std::string, std::pair<uint64_t, uint64_t>> district_open;
  std::vector<const FacilitySpec *> candidates;

  for (const FacilitySpec &facility : specs) {
    ++status_counts[facility.status];
    auto &all = district_all[facility.district];
    ++all.first;
    all.second += facility.capacity;
    if (facility.status == "OPEN") {
      candidates.push_back(&facility);
      auto &open = district_open[facility.district];
      ++open.first;
      open.second += facility.capacity;
    }
  }
  std::sort(candidates.begin(), candidates.end(),
            [](const FacilitySpec *left, const FacilitySpec *right) {
              return left->id < right->id;
            });

  std::string json;
  json += "{\n";
  json += "  \"schema\": \"fk-generator-ground-truth/1\",\n";
  json += "  \"seed\": " + std::to_string(seed) + ",\n";
  json += "  \"scale\": " + json_quote(scale.name) + ",\n";
  json += "  \"counts\": {\n";
  json += "    \"physical_records\": " + std::to_string(physical_records) + ",\n";
  json += "    \"unique_facilities\": " + std::to_string(specs.size()) + ",\n";
  json += "    \"duplicate_events\": " + std::to_string(scale.duplicate_events) + ",\n";
  json += "    \"candidate_facilities\": " + std::to_string(candidates.size()) + "\n";
  json += "  },\n";
  json += "  \"candidate_ids\": [";
  for (size_t i = 0; i < candidates.size(); ++i) {
    if (i) json += ", ";
    json += json_quote(candidates[i]->id);
  }
  json += "],\n";
  json += "  \"district_stats\": [";
  bool first_district = true;
  for (const auto &[district, all] : district_all) {
    const auto open_it = district_open.find(district);
    const uint64_t open_count = open_it == district_open.end() ? 0 : open_it->second.first;
    const uint64_t slots = open_it == district_open.end() ? 0 : open_it->second.second;
    if (!first_district) json += ",";
    first_district = false;
    json += "\n    {\"district\": " + json_quote(district) +
            ", \"all_facility_count\": " + std::to_string(all.first) +
            ", \"total_capacity\": " + std::to_string(all.second) +
            ", \"candidate_facility_count\": " + std::to_string(open_count) +
            ", \"available_slots\": " + std::to_string(slots) + "}";
  }
  json += "\n  ],\n";
  json += "  \"status_counts\": [";
  bool first_status = true;
  for (const auto &[status, count] : status_counts) {
    if (!first_status) json += ",";
    first_status = false;
    json += "\n    {\"status\": " + json_quote(status) +
            ", \"unique_facility_count\": " + std::to_string(count) + "}";
  }
  json += "\n  ]\n}\n";
  return json;
}

struct GeneratedScaleResult {
  ScaleSpec spec;
  uint64_t bytes = 0;
  uint64_t physical_records = 0;
  std::string split_manifest_json;
};

GeneratedScaleResult generate_scale(const fs::path &root, uint64_t seed,
                                    const ScaleSpec &scale,
                                    uint32_t scale_index) {
  std::mt19937_64 rng(seed + scale_index * 0x9e3779b97f4a7c15ULL);
  std::vector<FacilitySpec> specs;
  specs.reserve(static_cast<size_t>(scale.unique_facilities));
  for (uint64_t i = 0; i < scale.unique_facilities; ++i) {
    specs.push_back(make_facility(i, scale.district_count, rng));
  }

  std::vector<uint64_t> events;
  events.reserve(static_cast<size_t>(scale.unique_facilities +
                                     scale.duplicate_events));
  for (uint64_t i = 0; i < scale.unique_facilities; ++i) {
    events.push_back(static_cast<uint64_t>(i));
  }
  std::mt19937_64 duplicate_rng(seed ^ (scale_index + 1) * 0xbf58476d1ce4e5b9ULL);
  for (uint64_t i = 0; i < scale.duplicate_events; ++i) {
    events.push_back(duplicate_rng() % scale.unique_facilities);
  }
  std::shuffle(events.begin(), events.end(), rng);

  const fs::path dataset_path = root / "datasets" / (scale.name + ".bin");
  const fs::path index_path = root / "datasets" / (scale.name + ".records.jsonl");
  const fs::path ground_truth_path =
      root / "references" / (scale.name + ".generator-ground-truth.json");
  const fs::path split_dir = root / "splits" / scale.name;
  fs::create_directories(dataset_path.parent_path());
  fs::create_directories(ground_truth_path.parent_path());
  fs::create_directories(split_dir);

  std::ofstream stream_out(dataset_path, std::ios::binary | std::ios::trunc);
  if (!stream_out) throw std::runtime_error("cannot write " + dataset_path.string());

  std::vector<uint64_t> first_offsets(specs.size(), UINT64_MAX);
  std::vector<uint64_t> event_offsets;
  event_offsets.reserve(events.size());
  uint64_t offset = 0;
  for (uint64_t event_index : events) {
    const FacilitySpec &facility = specs[static_cast<size_t>(event_index)];
    event_offsets.push_back(offset);
    if (first_offsets[static_cast<size_t>(event_index)] == UINT64_MAX) {
      first_offsets[static_cast<size_t>(event_index)] = offset;
    }
    stream_out.write(facility.payload.data(),
                     static_cast<std::streamsize>(facility.payload.size()));
    stream_out.put('\n');
    offset += facility.payload.size() + 1;
  }
  stream_out.close();
  if (!stream_out) throw std::runtime_error("stream write failed");

  write_records_index(index_path, specs, first_offsets);
  write_text_file(ground_truth_path,
                  build_ground_truth(scale, seed, specs, events.size()));

  const std::string stream_bytes = read_binary_file(dataset_path);
  const uint64_t total_bytes = static_cast<uint64_t>(stream_bytes.size());

  std::vector<ChunkPlan> plans;
  std::vector<CutAudit> audits;
  std::vector<std::string> scheme_names;

  ChunkPlan byte_plan;
  byte_plan.scheme = "byte";
  byte_plan.total_bytes = total_bytes;
  byte_plan.mode = fkplan::kModeFixed;
  byte_plan.fixed_size = 1;
  plans.push_back(byte_plan);
  audits.push_back(audit_plan(stream_bytes, byte_plan));
  scheme_names.push_back("byte");

  ChunkPlan regular_plan;
  regular_plan.scheme = "regular";
  regular_plan.total_bytes = total_bytes;
  regular_plan.mode = fkplan::kModeFixed;
  regular_plan.fixed_size = kRegularChunkBytes;
  plans.push_back(regular_plan);
  audits.push_back(audit_plan(stream_bytes, regular_plan));
  scheme_names.push_back("regular");

  std::vector<uint64_t> tag_cuts;
  uint64_t forced_tag_boundaries = 0;
  static const char *labels[] = {"ID=", "D=", "H=", "C=", "S=", "N="};
  for (size_t event = 0; event < events.size(); ++event) {
    const FacilitySpec &facility = specs[static_cast<size_t>(events[event])];
    const uint64_t line_offset = event_offsets[event];
    const std::string &payload = facility.payload;
    auto add_cut = [&](uint64_t cut) {
      if (cut > 0 && cut < total_bytes) tag_cuts.push_back(cut);
    };
    for (uint64_t k = 1; k <= 6; ++k) {
      add_cut(line_offset + k);
      ++forced_tag_boundaries;
    }
    for (const char *label : labels) {
      const std::string label_text = label;
      const size_t position = payload.find(label_text);
      if (position == std::string::npos) continue;
      for (size_t k = 1; k <= label_text.size(); ++k) {
        add_cut(line_offset + position + k);
        ++forced_tag_boundaries;
      }
    }
    for (size_t position = 0; position < payload.size(); ++position) {
      if (payload[position] == '|') {
        add_cut(line_offset + position);
        add_cut(line_offset + position + 1);
      }
    }
  }
  ChunkPlan half_plan;
  half_plan.scheme = "half_tag";
  half_plan.total_bytes = total_bytes;
  half_plan.mode = fkplan::kModeLengths;
  half_plan.lengths = lengths_from_cuts(total_bytes, std::move(tag_cuts));
  plans.push_back(half_plan);
  CutAudit half_audit = audit_plan(stream_bytes, half_plan);
  half_audit.forced_half_tag_boundaries = forced_tag_boundaries;
  audits.push_back(half_audit);
  scheme_names.push_back("half_tag");

  std::vector<uint64_t> utf8_cuts;
  for (size_t i = 0; i < stream_bytes.size();) {
    const unsigned char lead = static_cast<unsigned char>(stream_bytes[i]);
    size_t sequence_length = 1;
    if (lead < 0x80) {
      ++i;
      continue;
    } else if ((lead & 0xE0u) == 0xC0u) {
      sequence_length = 2;
    } else if ((lead & 0xF0u) == 0xE0u) {
      sequence_length = 3;
    } else if ((lead & 0xF8u) == 0xF0u) {
      sequence_length = 4;
    } else {
      ++i;
      continue;
    }
    bool valid = i + sequence_length <= stream_bytes.size();
    for (size_t j = 1; j < sequence_length && valid; ++j) {
      const unsigned char continuation =
          static_cast<unsigned char>(stream_bytes[i + j]);
      if ((continuation & 0xC0u) != 0x80u) valid = false;
    }
    if (!valid) {
      ++i;
      continue;
    }
    for (size_t j = 1; j < sequence_length; ++j) {
      utf8_cuts.push_back(static_cast<uint64_t>(i + j));
    }
    i += sequence_length;
  }
  ChunkPlan utf8_plan;
  utf8_plan.scheme = "utf8_mid";
  utf8_plan.total_bytes = total_bytes;
  utf8_plan.mode = fkplan::kModeLengths;
  utf8_plan.lengths = lengths_from_cuts(total_bytes, utf8_cuts);
  plans.push_back(utf8_plan);
  audits.push_back(audit_plan(stream_bytes, utf8_plan));
  scheme_names.push_back("utf8_mid");

  ChunkPlan burst_plan;
  burst_plan.scheme = "burst";
  burst_plan.total_bytes = total_bytes;
  burst_plan.mode = fkplan::kModeLengths;
  std::mt19937_64 burst_rng(seed ^ (scale_index + 101) *
                                     0x94d049bb133111ebULL);
  std::vector<uint64_t> burst_cuts;
  uint64_t position = 0;
  while (position < total_bytes) {
    const uint64_t bucket = burst_rng() % 100;
    uint64_t length;
    if (bucket < 25) {
      length = 1 + burst_rng() % 15;
    } else if (bucket < 70) {
      length = 64 + burst_rng() % 4096;
    } else {
      length = 8192 + burst_rng() % 65536;
    }
    if (length > total_bytes - position) length = total_bytes - position;
    position += length;
    if (position < total_bytes) burst_cuts.push_back(position);
  }
  for (size_t i = 0; i < std::min<size_t>(256, utf8_cuts.size()); ++i) {
    burst_cuts.push_back(utf8_cuts[i]);
  }
  burst_plan.lengths = lengths_from_cuts(total_bytes, std::move(burst_cuts));
  plans.push_back(burst_plan);
  audits.push_back(audit_plan(stream_bytes, burst_plan));
  scheme_names.push_back("burst");

  std::string manifest = "{\n  \"schema\": \"fk-split-manifest/1\",\n";
  manifest += "  \"seed\": " + std::to_string(seed) + ",\n";
  manifest += "  \"scale\": " + json_quote(scale.name) + ",\n";
  manifest += "  \"schemes\": [\n";
  for (size_t i = 0; i < plans.size(); ++i) {
    const ChunkPlan &plan = plans[i];
    const CutAudit &audit = audits[i];
    const fs::path plan_path = split_dir / (scheme_names[i] + ".plan");
    std::string plan_error;
    if (!fkplan::write_plan(plan_path, plan, plan_error)) {
      throw std::runtime_error(plan_error);
    }
    manifest += "    {";
    manifest += "\"scheme\": " + json_quote(scheme_names[i]) + ", ";
    manifest += "\"plan\": " + json_quote(("splits/" + scale.name + "/" +
                                           scheme_names[i] + ".plan")) + ", ";
    manifest += "\"mode\": " + std::to_string(plan.mode) + ", ";
    manifest += "\"fixed_size\": " + std::to_string(plan.fixed_size) + ", ";
    manifest += "\"chunk_count\": " + std::to_string(fkplan::chunk_count(plan)) + ", ";
    manifest += "\"audit\": {";
    manifest += "\"chunks\": " + std::to_string(audit.chunks) + ", ";
    manifest += "\"inside_utf8_boundaries\": " +
                std::to_string(audit.utf8_internal_boundaries) + ", ";
    manifest += "\"delimiter_adjacent_boundaries\": " +
                std::to_string(audit.delimiter_adjacent_boundaries) + ", ";
    manifest += "\"forced_half_tag_boundaries\": " +
                std::to_string(audit.forced_half_tag_boundaries);
    manifest += "}}";
    manifest += i + 1 == plans.size() ? "\n" : ",\n";
  }
  manifest += "  ]\n}\n";
  write_text_file(split_dir / "split-manifest.json", manifest);

  GeneratedScaleResult result;
  result.spec = scale;
  result.bytes = total_bytes;
  result.physical_records = events.size();
  result.split_manifest_json = manifest;
  return result;
}

void write_crosstalk_fixtures(const fs::path &root) {
  const fs::path dir = root / "crosstalk";
  fs::create_directories(dir);
  auto build = [](const std::string &prefix, uint32_t count,
                  uint64_t seed_offset) {
    std::mt19937_64 rng(kDefaultSeed + seed_offset);
    std::string stream;
    std::vector<uint32_t> order(count);
    for (uint32_t i = 0; i < count; ++i) order[i] = i;
    std::shuffle(order.begin(), order.end(), rng);
    for (uint32_t event = 0; event < count + 4; ++event) {
      uint32_t i = event < count ? order[event] : static_cast<uint32_t>(rng() % count);
      const char *statuses[] = {"OPEN", "CLOSED", "MAINTENANCE", "TEMP_CLOSED"};
      const char *names[] = {"共享书屋", "邻里食堂", "健身驿站", "托育点", "老年活动站"};
      const char *districts[] = {"协同甲辖区", "协同乙辖区", "协同丙辖区"};
      char id[32];
      std::snprintf(id, sizeof(id), "%s-%04u", prefix.c_str(), i + 1);
      stream += "FAC/1|ID=" + std::string(id) + "|D=" + districts[i % 3] +
                "|H=08:00-18:00|C=" + std::to_string(60 + (i * 37) % 400) +
                "|S=" + std::string(statuses[i % 4]) +
                "|N=" + std::string(names[i % 5]) + std::to_string(i + 1) +
                (i % 3 == 0 ? "·试点" : "") + "\n";
    }
    return stream;
  };
  write_text_file(dir / "a.bin", build("XT-A", 24, 11));
  write_text_file(dir / "b.bin", build("XT-B", 24, 29));
}

int run_generate(const fs::path &root, uint64_t seed) {
  const std::vector<ScaleSpec> scales = {
      {"min", 500, 8, 100},
      {"small", 2000, 12, 400},
      {"medium", 20000, 24, 4000},
      {"bench", 48000, 32, 9600},
      {"max", 64000, 48, 12800},
  };
  fs::create_directories(root);
  write_crosstalk_fixtures(root);

  std::string dataset_manifest = "{\n  \"schema\": \"fk-dataset-manifest/1\",\n";
  dataset_manifest += "  \"seed\": " + std::to_string(seed) + ",\n";
  dataset_manifest += "  \"generator\": \"fk-generate\",\n";
  dataset_manifest += "  \"scales\": [\n";
  for (size_t i = 0; i < scales.size(); ++i) {
    const GeneratedScaleResult generated =
        generate_scale(root, seed, scales[i], static_cast<uint32_t>(i));
    dataset_manifest += "    {";
    dataset_manifest += "\"name\": " + json_quote(scales[i].name) + ", ";
    dataset_manifest += "\"stream\": " +
                        json_quote(("datasets/" + scales[i].name + ".bin")) + ", ";
    dataset_manifest += "\"records_index\": " +
                        json_quote(("datasets/" + scales[i].name + ".records.jsonl")) + ", ";
    dataset_manifest += "\"split_manifest\": " +
                        json_quote(("splits/" + scales[i].name + "/split-manifest.json")) + ", ";
    dataset_manifest += "\"reference\": " +
                        json_quote(("references/" + scales[i].name + ".reference.json")) + ", ";
    dataset_manifest += "\"generator_ground_truth\": " +
                        json_quote(("references/" + scales[i].name +
                                    ".generator-ground-truth.json")) + ", ";
    dataset_manifest += "\"unique_facilities\": " +
                        std::to_string(scales[i].unique_facilities) + ", ";
    dataset_manifest += "\"duplicate_events\": " +
                        std::to_string(scales[i].duplicate_events) + ", ";
    dataset_manifest += "\"physical_records\": " +
                        std::to_string(generated.physical_records) + ", ";
    dataset_manifest += "\"bytes\": " + std::to_string(generated.bytes);
    dataset_manifest += "}";
    dataset_manifest += (i + 1 == scales.size() ? "\n" : ",\n");
    std::cout << "generated " << scales[i].name << ": "
              << generated.physical_records << " records, "
              << generated.bytes << " bytes\n";
  }
  dataset_manifest += "  ]\n}\n";
  write_text_file(root / "datasets" / "manifest.json", dataset_manifest);
  std::cout << "seed=" << seed << " root=" << root.string() << "\n";
  return 0;
}

} // namespace

int main(int argc, char **argv) {
  fs::path root = "generated";
  uint64_t seed = kDefaultSeed;
  for (int i = 1; i < argc; ++i) {
    const std::string argument = argv[i];
    if (argument == "--root" && i + 1 < argc) {
      root = argv[++i];
    } else if (argument == "--seed" && i + 1 < argc) {
      seed = std::stoull(argv[++i]);
    } else if (argument == "--help" || argument == "-h") {
      std::cout << "Usage: fk-generate [--root generated] [--seed 20261209]\n";
      return 0;
    } else {
      std::cerr << "Unknown argument: " << argument << "\n";
      return 2;
    }
  }
  try {
    return run_generate(root, seed);
  } catch (const std::exception &error) {
    std::cerr << "fk-generate failed: " << error.what() << "\n";
    return 1;
  }
}
