#include "sectorledger/core.hpp"
#include "sectorledger/json.hpp"
#include "sectorledger/output.hpp"

#include <chrono>
#include <cstdint>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <limits>
#include <map>
#include <stdexcept>
#include <string>
#include <vector>

namespace sectorledger {
namespace {

namespace fs = std::filesystem;
using Clock = std::chrono::steady_clock;

struct Options {
  std::map<std::string, std::string> values;

  bool has(const std::string& key) const { return values.find(key) != values.end(); }

  std::string get(const std::string& key, const std::string& fallback = "") const {
    auto found = values.find(key);
    return found == values.end() ? fallback : found->second;
  }

  unsigned getUnsigned(const std::string& key, unsigned fallback) const {
    auto found = values.find(key);
    if (found == values.end()) return fallback;
    return static_cast<unsigned>(std::stoul(found->second));
  }

  uint64_t getUint64(const std::string& key, uint64_t fallback) const {
    auto found = values.find(key);
    if (found == values.end()) return fallback;
    return std::stoull(found->second);
  }

  double getDouble(const std::string& key, double fallback) const {
    auto found = values.find(key);
    if (found == values.end()) return fallback;
    return std::stod(found->second);
  }

  bool flagEnabled(const std::string& key, bool fallback) const {
    auto found = values.find(key);
    if (found == values.end()) return fallback;
    return found->second != "false" && found->second != "0";
  }
};

Options parseOptions(int argc, char** argv) {
  Options options;
  for (int index = 2; index < argc; ++index) {
    std::string argument = argv[index];
    if (argument.rfind("--", 0) != 0) continue;
    std::string key = argument.substr(2);
    if (key == "no-details") {
      options.values["details"] = "false";
      continue;
    }
    if (index + 1 < argc && std::string(argv[index + 1]).rfind("--", 0) != 0) {
      options.values[key] = argv[++index];
    } else {
      options.values[key] = "true";
    }
  }
  return options;
}

void printUsage() {
  std::cerr <<
      "Usage:\n"
      "  sectorledger review --definition <definition.json> --points <points.jsonl> --out <dir> "
      "[--reference <reference.jsonl>] [--threads N] [--chunk-size N] "
      "[--batch-label L] [--split-label L] [--submission-order O]\n"
      "  sectorledger replay --definition <definition.json> --manifest <manifest.json> --out <dir> "
      "[--threads N]\n"
      "  sectorledger bench --definition <definition.json> --batches 500 --warmup-batches 20 "
      "--points-per-batch 200000 --threads 8 [--profile standard|high] [--out report.json]\n"
      "  sectorledger stream-memory --definition <definition.json> --input <points.spt> "
      "[--chunk-size 65536] [--threads 1] [--out report.json]\n"
      "  sectorledger query --definition <definition.json> --points <points.jsonl> "
      "[--point-id ID | --index N | --point-number N]\n"
      "  sectorledger query --details <details.jsonl> --point-id ID\n";
}

RunLabels labelsFromOptions(const Options& options,
                             const std::string& defaultBatch,
                             const std::string& defaultSplit,
                             const std::string& defaultOrder) {
  RunLabels labels;
  labels.batch_label = options.get("batch-label", defaultBatch);
  labels.split_label = options.get("split-label", defaultSplit);
  labels.submission_order = options.get("submission-order", defaultOrder);
  return labels;
}

struct ReferenceRecord {
  std::string point_id;
  int sector = 0;
  Verdict verdict = Verdict::Interior;
  bool present = false;
};

bool nextReferenceRecord(std::ifstream& input, ReferenceRecord& record) {
  std::string line;
  while (std::getline(input, line)) {
    if (line.find_first_not_of(" \t\r\n") == std::string::npos) continue;
    JsonValue value = parseJsonString(line);
    record.present = true;
    record.point_id = value.find("point_id")->asString();
    record.sector = static_cast<int>(value.find("sector")->asInt());
    record.verdict = verdictFromName(value.find("verdict")->asString());
    return true;
  }
  record.present = false;
  return false;
}

BatchStats reviewPointFile(const Definition& definition,
                            ReviewEngine& engine,
                            const std::string& pointsPath,
                            const std::string& detailPath,
                            const RunLabels& labels,
                            size_t chunkSize,
                            ReferenceComparison* comparison = nullptr,
                            const std::string& referencePath = "") {
  std::ifstream points(pointsPath, std::ios::binary);
  if (!points) throw std::runtime_error("cannot open points file: " + pointsPath);

  std::ofstream details;
  if (!detailPath.empty()) {
    ensureParentDirectory(detailPath);
    details.open(detailPath, std::ios::binary | std::ios::trunc);
    if (!details) throw std::runtime_error("cannot write details: " + detailPath);
  }

  std::ifstream reference;
  if (comparison != nullptr && !referencePath.empty()) {
    reference.open(referencePath, std::ios::binary);
    if (!reference) throw std::runtime_error("cannot open reference: " + referencePath);
  }

  BatchStats total(definition.sectorCount());
  std::vector<Point> chunk;
  chunk.reserve(chunkSize);
  std::vector<Decision> decisions;
  uint64_t recordIndex = 0;
  std::string line;

  auto processChunk = [&](std::vector<Point>& current) {
    BatchStats chunkStats = engine.review(current, &decisions);
    total.merge(chunkStats);
    for (size_t index = 0; index < current.size(); ++index) {
      const Point& point = current[index];
      const Decision& decision = decisions[index];
      if (details) {
        details << detailJsonLine(point, decision, definition, labels) << '\n';
      }
      if (comparison != nullptr && reference.is_open()) {
        ReferenceRecord expected;
        if (nextReferenceRecord(reference, expected)) {
          ++comparison->reference_count;
          ++comparison->compared_count;
          if (expected.point_id != point.id) {
            ++comparison->sector_mismatch_count;
            if (comparison->mismatch_point_ids.size() < 100) {
              comparison->mismatch_point_ids.push_back(point.id + ":id");
            }
          }
          if (expected.sector != decision.sector) {
            ++comparison->sector_mismatch_count;
            if (comparison->mismatch_point_ids.size() < 100) {
              comparison->mismatch_point_ids.push_back(point.id);
            }
          }
          if (expected.verdict != decision.verdict) {
            ++comparison->verdict_mismatch_count;
            if (comparison->mismatch_point_ids.size() < 100) {
              comparison->mismatch_point_ids.push_back(point.id + ":verdict");
            }
          }
        } else {
          ++comparison->detail_without_reference;
          if (comparison->mismatch_point_ids.size() < 100) {
            comparison->mismatch_point_ids.push_back(point.id);
          }
        }
      }
    }
  };

  while (std::getline(points, line)) {
    if (line.find_first_not_of(" \t\r\n") == std::string::npos) continue;
    Point point;
    std::string error;
    if (!readJsonlPointLine(line, point, &error)) {
      throw std::runtime_error("invalid point record in " + pointsPath + ": " + error);
    }
    point.source_index = recordIndex++;
    chunk.push_back(std::move(point));
    if (chunk.size() >= chunkSize) {
      processChunk(chunk);
      chunk.clear();
    }
  }
  if (!chunk.empty()) processChunk(chunk);

  if (details) details.close();

  if (comparison != nullptr && reference.is_open()) {
    ReferenceRecord leftover;
    while (nextReferenceRecord(reference, leftover)) {
      ++comparison->reference_count;
      ++comparison->reference_without_detail;
      if (comparison->mismatch_point_ids.size() < 100) {
        comparison->mismatch_point_ids.push_back(leftover.point_id);
      }
    }
  }
  return total;
}

int runReview(const Options& options) {
  std::string definitionPath = options.get("definition");
  std::string pointsPath = options.get("points");
  std::string outDir = options.get("out");
  if (definitionPath.empty() || pointsPath.empty() || outDir.empty()) {
    printUsage();
    return 2;
  }

  Definition definition = Definition::load(definitionPath);
  unsigned threads = options.getUnsigned("threads", 1);
  size_t chunkSize = static_cast<size_t>(options.getUint64("chunk-size", 65536));
  if (chunkSize == 0) chunkSize = 65536;
  ReviewEngine engine(definition, threads);
  RunLabels labels = labelsFromOptions(options, "review-batch", "whole-file-v1", "input-order");
  fs::create_directories(outDir);

  bool writeDetails = options.flagEnabled("details", true);
  std::string detailPath = writeDetails ? (outDir + "/details.jsonl") : std::string();
  std::string summaryPath = outDir + "/sector_summary.json";
  std::string referencePath = options.get("reference");
  ReferenceComparison comparison;
  ReferenceComparison* comparisonPointer = referencePath.empty() ? nullptr : &comparison;

  BatchStats stats = reviewPointFile(definition, engine, pointsPath, detailPath, labels,
                                    chunkSize, comparisonPointer, referencePath);
  writeSummaryFile(summaryPath, definition, stats, labels);

  int exitCode = 0;
  if (comparisonPointer != nullptr) {
    writeReferenceComparisonFile(outDir + "/reference_comparison.json", comparison);
    if (comparison.differenceCount() != 0) exitCode = 3;
  }

  std::string output = "{\"ok\":true,\"command\":\"review\",\"points\":" +
                      std::to_string(stats.points) + ",\"sectors\":" +
                      std::to_string(definition.sectorCount()) +
                      ",\"boundary_hits\":" + std::to_string(stats.boundary_hits) +
                      ",\"overlap_hits\":" + std::to_string(stats.overlap_hits) +
                      ",\"out\":\"" + jsonEscape(absolutePath(outDir)) + "\",\"details\":\"" +
                      jsonEscape(absolutePath(detailPath)) + "\",\"summary\":\"" +
                      jsonEscape(absolutePath(summaryPath)) + "\"}";
  std::cout << output << '\n';
  return exitCode;
}

std::string resolveManifestPath(const std::string& manifestPath, const std::string& relative) {
  fs::path candidate(relative);
  if (candidate.is_absolute()) return candidate.string();
  return (fs::path(manifestPath).parent_path() / candidate).lexically_normal().string();
}

int runReplay(const Options& options) {
  std::string definitionPath = options.get("definition");
  std::string manifestPath = options.get("manifest");
  std::string outDir = options.get("out");
  if (definitionPath.empty() || manifestPath.empty() || outDir.empty()) {
    printUsage();
    return 2;
  }

  Definition definition = Definition::load(definitionPath);
  JsonValue manifest = parseJsonFile(manifestPath);
  if (!manifest.isObject() || manifest.find("batches") == nullptr ||
      !manifest.find("batches")->isArray()) {
    throw std::runtime_error("replay manifest must contain a batches array: " + manifestPath);
  }

  RunLabels topLabels;
  topLabels.split_label = manifest.find("split_label")->asString("replay");
  topLabels.submission_order = manifest.find("submission_order")->asString("submission");
  topLabels.batch_label = topLabels.split_label;

  unsigned threads = options.getUnsigned("threads", 1);
  ReviewEngine engine(definition, threads);
  fs::create_directories(outDir + "/batch_summaries");
  fs::create_directories(outDir + "/batch_details");

  std::string mergedPath = outDir + "/merged_details.jsonl";
  std::ofstream merged(mergedPath, std::ios::binary | std::ios::trunc);
  if (!merged) throw std::runtime_error("cannot write merged details: " + mergedPath);

  BatchStats total(definition.sectorCount());
  std::vector<ReplayBatchInfo> batchInfos;
  uint32_t batchCount = 0;

  for (const JsonValue& entry : manifest.find("batches")->asArray()) {
    if (!entry.isObject()) throw std::runtime_error("manifest batch entry must be an object");
    std::string relativePath = entry.find("path")->asString();
    if (relativePath.empty()) throw std::runtime_error("manifest batch missing path");
    std::string batchFile = resolveManifestPath(manifestPath, relativePath);
    char labelBuffer[32];
    std::snprintf(labelBuffer, sizeof(labelBuffer), "batch-%03u", batchCount);
    std::string batchLabel = entry.find("batch_label") != nullptr
                                 ? entry.find("batch_label")->asString()
                                 : std::string(labelBuffer);

    RunLabels labels = topLabels;
    labels.batch_label = batchLabel;
    if (entry.find("split_label") != nullptr) labels.split_label = entry.find("split_label")->asString();
    if (entry.find("submission_order") != nullptr)
      labels.submission_order = entry.find("submission_order")->asString();

    std::string detailPath = outDir + "/batch_details/" + batchLabel + ".jsonl";
    std::string summaryPath = outDir + "/batch_summaries/" + batchLabel + ".json";
    BatchStats batchStats = reviewPointFile(definition, engine, batchFile, detailPath, labels, 65536);
    writeSummaryFile(summaryPath, definition, batchStats, labels);

    std::string detailBytes = readFileBytes(detailPath);
    merged.write(detailBytes.data(), static_cast<std::streamsize>(detailBytes.size()));

    total.merge(batchStats);
    batchInfos.push_back({batchLabel, labels.split_label, labels.submission_order,
                          batchStats.points, batchStats.boundary_hits, batchStats.overlap_hits});
    ++batchCount;
  }
  merged.close();

  RunLabels summaryLabels = topLabels;
  std::string summaryPath = outDir + "/replay_summary.json";
  writeReplaySummaryFile(summaryPath, summaryLabels, batchCount, total, batchInfos,
                         absolutePath(mergedPath));
  std::cout << replaySummaryJson(summaryLabels, batchCount, total, batchInfos,
                                 absolutePath(mergedPath))
            << '\n';
  return 0;
}

uint64_t splitmix64(uint64_t& state) {
  state += 0x9e3779b97f4a7c15ULL;
  uint64_t value = state;
  value = (value ^ (value >> 30)) * 0xbf58476d1ce4e5b9ULL;
  value = (value ^ (value >> 27)) * 0x94d049bb133111ebULL;
  return value ^ (value >> 31);
}

void fillBenchmarkBatch(std::vector<RawPoint>& batch, uint64_t seed) {
  uint64_t state = seed;
  const double inverseU64 = 1.0 / static_cast<double>(UINT64_MAX);
  for (size_t index = 0; index < batch.size(); ++index) {
    double first = static_cast<double>(splitmix64(state)) * inverseU64;
    double second = static_cast<double>(splitmix64(state)) * inverseU64;
    batch[index].id = static_cast<uint64_t>(index + 1);
    batch[index].angle_deg = first * 360.0;
    batch[index].radius_mm = 1.0 + second * 119.0;
  }
}

int runBench(const Options& options) {
  std::string definitionPath = options.get("definition");
  if (definitionPath.empty()) {
    printUsage();
    return 2;
  }
  Definition definition = Definition::load(definitionPath);
  unsigned threads = options.getUnsigned("threads", 1);
  int batches = static_cast<int>(options.getUint64("batches", 500));
  int warmup = static_cast<int>(options.getUint64("warmup-batches", 20));
  uint64_t pointsPerBatch = options.getUint64("points-per-batch", 200000);
  std::string profile = options.get("profile", "standard");
  double requiredThroughput = profile == "high" ? 50000000.0 : 20000000.0;
  double requiredP95 = profile == "high" ? 120.0 : 60.0;
  uint64_t seed = options.getUint64("seed", 20261211);

  ReviewEngine engine(definition, threads);
  std::vector<RawPoint> batch(static_cast<size_t>(pointsPerBatch));
  fillBenchmarkBatch(batch, seed);

  auto wallStart = Clock::now();
  for (int warm = 0; warm < warmup; ++warm) {
    fillBenchmarkBatch(batch, seed + static_cast<uint64_t>(warm + 1));
    BatchStats warmStats = engine.review(batch);
    if (warmStats.points != pointsPerBatch) throw std::runtime_error("warmup batch size mismatch");
  }

  std::vector<double> samples;
  samples.reserve(static_cast<size_t>(batches));
  double kernelSecondsSum = 0.0;
  uint64_t checksum = 0;
  for (int batchIndex = 0; batchIndex < batches; ++batchIndex) {
    fillBenchmarkBatch(batch, seed + 100000ULL + static_cast<uint64_t>(batchIndex));
    auto start = Clock::now();
    BatchStats stats = engine.review(batch);
    auto finish = Clock::now();
    double milliseconds = std::chrono::duration<double, std::milli>(finish - start).count();
    samples.push_back(milliseconds);
    kernelSecondsSum += milliseconds / 1000.0;
    checksum += stats.boundary_hits + stats.overlap_hits + stats.interior_points;
  }
  double wallSeconds = std::chrono::duration<double>(Clock::now() - wallStart).count();
  if (checksum != static_cast<uint64_t>(batches) * pointsPerBatch) {
    throw std::runtime_error("benchmark accounting checksum failed");
  }

  std::vector<double> sorted = samples;
  std::sort(sorted.begin(), sorted.end());
  double mean = 0.0;
  for (double sample : samples) mean += sample;
  mean /= static_cast<double>(samples.size());
  double p95 = percentileLinear(samples, 95.0);
  double p50 = percentileLinear(samples, 50.0);
  double totalPoints = static_cast<uint64_t>(batches) * pointsPerBatch;
  double kernelThroughput = kernelSecondsSum > 0.0
                                ? static_cast<double>(totalPoints) / kernelSecondsSum
                                : 0.0;
  double endToEndThroughput = wallSeconds > 0.0
                                  ? static_cast<double>(totalPoints) / wallSeconds
                                  : 0.0;
  bool passes = kernelThroughput >= requiredThroughput && p95 <= requiredP95;
  std::string combo = profile == "high" ? "high_50m_120ms" : "standard_20m_60ms";

  BenchmarkReport report;
  report.profile = profile;
  report.selected_combo = combo;
  report.passes_selected_combo = passes;
  report.batches = batches;
  report.warmup_batches = warmup;
  report.threads = static_cast<int>(threads);
  report.points_per_batch = pointsPerBatch;
  report.total_points = totalPoints;
  report.latency_ms = samples;
  report.p95_latency_ms = p95;
  report.p95_linear_latency_ms = p95;
  report.p50_latency_ms = p50;
  report.mean_latency_ms = mean;
  report.min_latency_ms = sorted.front();
  report.max_latency_ms = sorted.back();
  report.kernel_seconds_sum = kernelSecondsSum;
  report.wall_seconds_including_batch_fill = wallSeconds;
  report.throughput_points_per_second = kernelThroughput;
  report.end_to_end_throughput_points_per_second = endToEndThroughput;
  report.required_throughput_points_per_second = requiredThroughput;
  report.required_p95_latency_ms = requiredP95;
  report.peak_rss_kib = currentPeakRssKib();
  report.definition = &definition;

  std::string json = benchmarkJson(report);
  std::cout << json << '\n';
  std::string outPath = options.get("out");
  if (!outPath.empty()) writeBenchmarkFile(outPath, report);
  return 0;
}

int runStreamMemory(const Options& options) {
  std::string definitionPath = options.get("definition");
  std::string inputPath = options.get("input");
  if (definitionPath.empty() || inputPath.empty()) {
    printUsage();
    return 2;
  }
  Definition definition = Definition::load(definitionPath);
  unsigned threads = options.getUnsigned("threads", 1);
  size_t chunkSize = static_cast<size_t>(options.getUint64("chunk-size", 65536));
  if (chunkSize == 0) chunkSize = 65536;

  std::ifstream input(inputPath, std::ios::binary);
  if (!input) throw std::runtime_error("cannot open binary point stream: " + inputPath);
  unsigned char header[24]{};
  input.read(reinterpret_cast<char*>(header), sizeof(header));
  if (input.gcount() != static_cast<std::streamsize>(sizeof(header))) {
    throw std::runtime_error("binary point stream header is truncated");
  }
  if (std::memcmp(header, "SCTPTS01", 8) != 0) {
    throw std::runtime_error("unsupported binary point stream magic");
  }
  uint32_t version = readLittleEndianU32(header + 8);
  uint64_t declaredCount = readLittleEndianU64(header + 16);
  if (version != 1) throw std::runtime_error("unsupported binary point stream version");

  ReviewEngine engine(definition, threads);
  BatchStats total(definition.sectorCount());
  std::vector<unsigned char> bytes(chunkSize * 24);
  std::vector<RawPoint> chunk;
  chunk.reserve(chunkSize);
  uint64_t processed = 0;

  auto start = Clock::now();
  while (input) {
    input.read(reinterpret_cast<char*>(bytes.data()),
               static_cast<std::streamsize>(bytes.size()));
    std::streamsize got = input.gcount();
    if (got == 0) break;
    if (got % 24 != 0) throw std::runtime_error("binary point stream record is truncated");
    size_t recordCount = static_cast<size_t>(got) / 24;
    chunk.clear();
    for (size_t index = 0; index < recordCount; ++index) {
      RawPoint point;
      if (!readSptRecord(bytes.data() + index * 24, point)) {
        throw std::runtime_error("invalid binary point record");
      }
      chunk.push_back(point);
    }
    total.merge(engine.review(chunk));
    processed += static_cast<uint64_t>(recordCount);
  }
  double elapsed = std::chrono::duration<double>(Clock::now() - start).count();
  if (processed != declaredCount) {
    throw std::runtime_error("binary stream count mismatch: declared=" +
                             std::to_string(declaredCount) + " processed=" +
                             std::to_string(processed));
  }

  MemoryStreamReport report;
  report.input_path = inputPath;
  report.declared_count = declaredCount;
  report.processed_points = processed;
  report.chunk_size = chunkSize;
  report.threads = threads;
  report.boundary_hit_points = total.boundary_hits;
  report.overlap_hit_points = total.overlap_hits;
  uint64_t sum = 0;
  for (const SectorCount& sector : total.sectors) sum += sector.count;
  report.sector_count_sum = sum;
  report.elapsed_seconds = elapsed;
  report.peak_rss_kib = currentPeakRssKib();
  report.definition = &definition;

  std::string json = memoryStreamJson(report);
  std::cout << json << '\n';
  std::string outPath = options.get("out");
  if (!outPath.empty()) writeMemoryStreamFile(outPath, report);
  return 0;
}

int runQuery(const Options& options) {
  std::string definitionPath = options.get("definition");
  std::string detailsPath = options.get("details");
  std::string pointsPath = options.get("points");
  std::string pointId = options.get("point-id");
  std::string pointNumber = options.get("point-number");
  uint64_t index = options.getUint64("index", std::numeric_limits<uint64_t>::max());

  if (!detailsPath.empty()) {
    std::ifstream details(detailsPath, std::ios::binary);
    if (!details) throw std::runtime_error("cannot open details: " + detailsPath);
    std::string line;
    while (std::getline(details, line)) {
      JsonValue record = parseJsonString(line);
      const JsonValue* idValue = record.find("point_id");
      const JsonValue* indexValue = record.find("index");
      bool matchesId = !pointId.empty() && idValue != nullptr && idValue->asString() == pointId;
      bool matchesIndex = index != std::numeric_limits<uint64_t>::max() && indexValue != nullptr &&
                           static_cast<uint64_t>(indexValue->asInt()) == index;
      bool matchesNumber = false;
      if (!pointNumber.empty() && idValue != nullptr) {
        std::string id = idValue->asString();
        size_t digits = id.find_last_not_of("0123456789");
        std::string suffix = digits == std::string::npos ? id : id.substr(digits + 1);
        matchesNumber = suffix == pointNumber;
      }
      if (matchesId || matchesIndex || matchesNumber) {
        std::cout << line << '\n';
        return 0;
      }
    }
    std::cerr << "point not found in details: " << pointId << '\n';
    return 5;
  }

  if (definitionPath.empty() || pointsPath.empty()) {
    printUsage();
    return 2;
  }
  Definition definition = Definition::load(definitionPath);
  std::ifstream points(pointsPath, std::ios::binary);
  if (!points) throw std::runtime_error("cannot open points: " + pointsPath);

  RunLabels labels = labelsFromOptions(options, "query", "on-demand-query", "single-point");
  std::string line;
  uint64_t recordIndex = 0;
  while (std::getline(points, line)) {
    if (line.find_first_not_of(" \t\r\n") == std::string::npos) continue;
    Point point;
    std::string error;
    if (!readJsonlPointLine(line, point, &error)) {
      throw std::runtime_error("invalid point record: " + error);
    }
    point.source_index = recordIndex;
    bool matchesId = !pointId.empty() && point.id == pointId;
    bool matchesIndex = index != std::numeric_limits<uint64_t>::max() && recordIndex == index;
    bool matchesNumber = false;
    if (!pointNumber.empty()) {
      size_t digits = point.id.find_last_not_of("0123456789");
      std::string suffix = digits == std::string::npos ? point.id : point.id.substr(digits + 1);
      matchesNumber = suffix == pointNumber;
    }
    if (matchesId || matchesIndex || matchesNumber) {
      Decision decision = definition.decide(point.angle_deg);
      std::cout << detailJsonLine(point, decision, definition, labels) << '\n';
      return 0;
    }
    ++recordIndex;
  }
  std::cerr << "point not found: " << pointId << '\n';
  return 5;
}

}  // namespace
}  // namespace sectorledger

int main(int argc, char** argv) {
  using namespace sectorledger;
  try {
    if (argc < 2) {
      printUsage();
      return 2;
    }
    std::string command = argv[1];
    Options options = parseOptions(argc, argv);
    if (command == "review") return runReview(options);
    if (command == "replay") return runReplay(options);
    if (command == "bench") return runBench(options);
    if (command == "stream-memory") return runStreamMemory(options);
    if (command == "query") return runQuery(options);
    if (command == "help" || command == "--help" || command == "-h") {
      printUsage();
      return 0;
    }
    std::cerr << "unknown command: " << command << '\n';
    printUsage();
    return 2;
  } catch (const std::exception& error) {
    std::cerr << "sectorledger: " << error.what() << '\n';
    return 1;
  }
}
