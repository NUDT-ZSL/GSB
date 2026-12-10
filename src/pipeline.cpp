#include "msmatch/core.hpp"

#include "msmatch/json.hpp"

#include <algorithm>
#include <atomic>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <map>
#include <numeric>
#include <sstream>
#include <tuple>
#include <sys/stat.h>
#include <thread>
#include <unistd.h>
#include <vector>

namespace msmatch {

namespace {

struct Job {
  int file_index = 0;
  int block_index = 0;
  std::string batch_id;
  int round = 0;
  std::string sample_id;
};

struct Accumulator {
  double weight = 0.0;
  double sum_we = 0.0;
  double sum_we2 = 0.0;
};

std::string joinThree(const std::string& a, const std::string& b, const std::string& c) {
  return joinPath(joinPath(a, b), c);
}

std::string quoteJson(const std::string& value) {
  return "\"" + json::escapeString(value) + "\"";
}

std::string boolJson(bool value) { return value ? "true" : "false"; }

std::string resultRow(const SampleGrid& grid, const CellResult& cell) {
  const std::string record_id = grid.batch_id + "/" + grid.sample_id + "/r" +
                                std::to_string(grid.round) + "/" + cell.tier;
  std::ostringstream out;
  out << "{\"schema\":" << quoteJson(kSchemaMatchResult)
      << ",\"batch_id\":" << quoteJson(grid.batch_id)
      << ",\"round\":" << grid.round
      << ",\"sample_id\":" << quoteJson(grid.sample_id)
      << ",\"record_id\":" << quoteJson(record_id)
      << ",\"tier_id\":" << cell.tier_id
      << ",\"tier\":" << quoteJson(cell.tier)
      << ",\"halfwidth\":" << cell.halfwidth
      << ",\"peak_count\":" << cell.peak_count
      << ",\"low_intensity_peak_count\":" << cell.low_intensity_count
      << ",\"empty\":" << boolJson(cell.empty)
      << ",\"quality\":" << fmtFixed(cell.quality, 10)
      << ",\"quality_before_renorm\":" << fmtFixed(cell.quality_pre_renorm, 10)
      << ",\"renorm_delta\":" << fmtFixed(cell.renorm_delta, 10)
      << ",\"renorm_flag\":" << boolJson(cell.renorm_flag)
      << ",\"attribution\":" << quoteJson(cell.attribution)
      << ",\"attribution_margin\":" << fmtFixed(cell.attribution_margin, 10)
      << ",\"matched_intensity_weight\":" << fmtFixed(cell.matched_intensity_weight, 10)
      << ",\"multi_candidate_full_peaks\":" << cell.multi_candidate_full
      << ",\"multi_candidate_attributed_peaks\":" << cell.multi_candidate_attributed
      << ",\"grade\":" << quoteJson(cell.grade) << "}";
  return out.str();
}

std::string directionRow(const SampleGrid& grid) {
  const CellResult& narrow = grid.cells[0];
  const CellResult& base = grid.cells[1];
  const CellResult& wide = grid.cells[2];
  const double delta_nb = base.quality - narrow.quality;
  const double delta_bw = wide.quality - base.quality;
  std::ostringstream out;
  out << "{\"schema\":\"msmatch/window-direction/v1\""
      << ",\"batch_id\":" << quoteJson(grid.batch_id)
      << ",\"round\":" << grid.round
      << ",\"sample_id\":" << quoteJson(grid.sample_id)
      << ",\"record_id\":" << quoteJson(grid.batch_id + "/" + grid.sample_id + "/r" +
                                        std::to_string(grid.round))
      << ",\"q_narrow\":" << fmtFixed(narrow.quality, 10)
      << ",\"q_base\":" << fmtFixed(base.quality, 10)
      << ",\"q_wide\":" << fmtFixed(wide.quality, 10)
      << ",\"delta_narrow_to_base\":" << fmtFixed(delta_nb, 10)
      << ",\"direction_narrow_to_base\":" << classifyDirection(delta_nb)
      << ",\"delta_base_to_wide\":" << fmtFixed(delta_bw, 10)
      << ",\"direction_base_to_wide\":" << classifyDirection(delta_bw) << "}";
  return out.str();
}

std::string renormRow(const SampleGrid& grid, const CellResult& cell) {
  const bool canonical = grid.round == 0 && cell.tier_id == 0;
  std::ostringstream out;
  out << "{\"schema\":\"msmatch/renorm-record/v1\""
      << ",\"record_id\":" << quoteJson(grid.batch_id + "/" + grid.sample_id + "/r" +
                                        std::to_string(grid.round) + "/" + cell.tier)
      << ",\"sample_record_id\":" << quoteJson(grid.batch_id + "/" + grid.sample_id)
      << ",\"batch_id\":" << quoteJson(grid.batch_id)
      << ",\"round\":" << grid.round
      << ",\"sample_id\":" << quoteJson(grid.sample_id)
      << ",\"tier_id\":" << cell.tier_id
      << ",\"tier\":" << quoteJson(cell.tier)
      << ",\"canonical_r0_base\":" << boolJson(canonical)
      << ",\"quality_after_renorm\":" << fmtFixed(cell.quality, 10)
      << ",\"quality_before_renorm\":" << fmtFixed(cell.quality_pre_renorm, 10)
      << ",\"renorm_delta\":" << fmtFixed(cell.renorm_delta, 10)
      << ",\"collision_weight\":" << fmtFixed(cell.collision_weight, 10)
      << ",\"multi_candidate_attributed_peaks\":" << cell.multi_candidate_attributed
      << ",\"peak_count\":" << cell.peak_count << "}";
  return out.str();
}

void writePeakDetails(std::ofstream& out, const PeakFile& file, const SampleBlock& block,
                      const CellResult& base_cell, const Panel& panel,
                      const Config& config) {
  const TierConfig& base_tier = config.tiers[config.tierSlot(0)];
  const std::vector<double> table = buildKernelTable(base_tier.halfwidth, config.sigma);
  const std::vector<int>& winner = panel.indicesFor(base_cell.attribution);
  for (size_t row = block.row_begin; row < block.row_begin + block.count; ++row) {
    const PeakEntry& peak = file.entries[row];
    const Candidate* best = nullptr;
    int best_distance = 0;
    double best_value = -1.0;
    for (int candidate_index : winner) {
      const Candidate& candidate = panel.candidates[candidate_index];
      int distance = std::abs(peak.pos - candidate.pos);
      if (distance > base_tier.halfwidth) continue;
      double value = table[static_cast<size_t>(distance)];
      if (value > best_value) {
        best_value = value;
        best = &candidate;
        best_distance = distance;
      }
    }
    out << "{\"schema\":\"msmatch/peak-detail/v1\""
        << ",\"entry_index\":" << peak.entry_index
        << ",\"batch_id\":" << quoteJson(file.batch_id)
        << ",\"round\":" << file.round
        << ",\"sample_id\":" << quoteJson(block.sample_id)
        << ",\"record_id\":" << quoteJson(file.batch_id + "/" + block.sample_id +
                                          "/r" + std::to_string(file.round))
        << ",\"pos\":" << peak.pos
        << ",\"intensity\":" << fmtFixed(peak.intensity, 3)
        << ",\"low_intensity\":" << boolJson(peak.intensity < config.low_intensity_threshold)
        << ",\"matched\":" << boolJson(best != nullptr)
        << ",\"best_candidate_id\":" << quoteJson(best ? best->id : "")
        << ",\"best_standard\":" << quoteJson(best ? best->standard : "")
        << ",\"distance\":" << best_distance << "}\n";
  }
}

SampleGrid computeGrid(const PeakFile& file, const SampleBlock& block,
                       const Panel& panel, const Config& config,
                       const std::vector<double>& kernel_table) {
  SampleGrid grid;
  grid.batch_id = file.batch_id;
  grid.sample_id = block.sample_id;
  grid.round = file.round;
  grid.entry_start = block.entry_start;
  grid.entry_end = block.entry_end;
  grid.cells.reserve(config.tiers.size());
  for (const TierConfig& tier : config.tiers) {
    grid.cells.push_back(matchCell(file, block, panel, tier, config, kernel_table));
  }
  return grid;
}

double medianOfFive(std::array<double, 5> values) {
  std::sort(values.begin(), values.end());
  return values[2];
}

json::Value dominantJson(const DominantSample& sample) {
  json::Value object = json::makeObject();
  json::setMember(object, "sample_id", json::makeString(sample.sample_id));
  json::setMember(object, "contribution", json::makeNumber(sample.contribution));
  json::setMember(object, "drift_weight", json::makeNumber(sample.weight));
  return object;
}

json::Value driftReportJson(const DriftReport& report) {
  json::Value root = json::makeObject();
  json::setMember(root, "schema", json::makeString(kSchemaDriftReport));
  json::setMember(root, "kernel", json::makeString(kKernelVersion));
  json::setMember(root, "direction_convention",
                  json::makeString("positive means measured peak positions shift toward "
                                   "larger quantized m/z relative to candidate positions"));

  json::Value season = json::makeObject();
  json::setMember(season, "global_shift_slope_per_batch",
                  json::makeNumber(report.global_shift_slope));
  json::setMember(season, "global_quality_slope_per_batch",
                  json::makeNumber(report.global_quality_slope));
  json::setMember(season, "quality_mean_first_batch", json::makeNumber(report.quality_first));
  json::setMember(season, "quality_mean_last_batch", json::makeNumber(report.quality_last));
  json::setMember(root, "season_trend", std::move(season));

  json::Value batches = json::makeArray();
  for (const DriftBatchStat& stat : report.batches) {
    json::Value item = json::makeObject();
    json::setMember(item, "batch_id", json::makeString(stat.batch_id));
    json::setMember(item, "order", json::makeNumber(stat.order));
    json::setMember(item, "drift_score_base", json::makeNumber(stat.score_base));
    json::setMember(item, "drifted", json::makeBool(stat.drifted));
    json::setMember(item, "direction", json::makeNumber(stat.direction));
    json::Value rounds = json::makeObject();
    for (const auto& [round, score] : stat.round_scores) {
      json::setMember(rounds, std::to_string(round), json::makeNumber(score));
    }
    json::setMember(item, "round_scores", std::move(rounds));
    json::Value tiers = json::makeObject();
    for (const auto& [tier, score] : stat.tier_scores) {
      json::setMember(tiers, tier, json::makeNumber(score));
    }
    json::setMember(item, "tier_scores", std::move(tiers));
    batches.items.push_back(std::move(item));
  }
  json::setMember(root, "batches", std::move(batches));

  json::Value episodes = json::makeArray();
  json::Value retest = json::makeArray();
  for (const DriftEpisode& episode : report.episodes) {
    json::Value ep = json::makeObject();
    json::setMember(ep, "episode_id", json::makeString(episode.episode_id));
    json::Value interval = json::makeObject();
    json::setMember(interval, "batch_from", json::makeString(episode.batch_start));
    json::setMember(interval, "batch_to", json::makeString(episode.batch_end));
    json::setMember(interval, "round_from",
                    json::makeNumber(episode.rounds_covered.empty() ? 0 : episode.rounds_covered.front()));
    json::setMember(interval, "round_to",
                    json::makeNumber(episode.rounds_covered.empty() ? 0 : episode.rounds_covered.back()));
    json::Value tier_array = json::makeArray();
    for (const std::string& tier : episode.tiers_covered) {
      tier_array.items.push_back(json::makeString(tier));
    }
    json::setMember(interval, "window_tiers", std::move(tier_array));
    json::setMember(ep, "interval", std::move(interval));
    json::setMember(ep, "direction", json::makeNumber(episode.direction));
    json::Value batch_ids = json::makeArray();
    for (const std::string& id : episode.batch_ids) {
      batch_ids.items.push_back(json::makeString(id));
    }
    json::setMember(ep, "affected_batch_ids", std::move(batch_ids));
    json::Value rounds_array = json::makeArray();
    for (int round : episode.rounds_covered) {
      rounds_array.items.push_back(json::makeNumber(round));
    }
    json::setMember(ep, "rounds_covered", std::move(rounds_array));
    json::Value tiers_covered = json::makeArray();
    for (const std::string& tier : episode.tiers_covered) {
      tiers_covered.items.push_back(json::makeString(tier));
    }
    json::setMember(ep, "tiers_covered", std::move(tiers_covered));
    json::Value dominants = json::makeArray();
    for (const DominantSample& sample : episode.dominant_samples) {
      dominants.items.push_back(dominantJson(sample));
    }
    json::setMember(ep, "dominant_samples", std::move(dominants));
    episodes.items.push_back(std::move(ep));

    for (const std::string& batch_id : episode.batch_ids) {
      json::Value item = json::makeObject();
      json::setMember(item, "batch_id", json::makeString(batch_id));
      json::setMember(item, "episode_id", json::makeString(episode.episode_id));
      json::setMember(item, "decision", json::makeString("RETEST_BATCH"));
      json::setMember(item, "interval", json::makeObject());
      json::Value& interval_ref = item.members.back().second;
      json::setMember(interval_ref, "batch_from", json::makeString(episode.batch_start));
      json::setMember(interval_ref, "batch_to", json::makeString(episode.batch_end));
      json::Value rounds_array2 = json::makeArray();
      for (int round : episode.rounds_covered) {
        rounds_array2.items.push_back(json::makeNumber(round));
      }
      json::setMember(interval_ref, "rounds_covered", std::move(rounds_array2));
      json::Value tiers_array2 = json::makeArray();
      for (const std::string& tier : episode.tiers_covered) {
        tiers_array2.items.push_back(json::makeString(tier));
      }
      json::setMember(interval_ref, "window_tiers", std::move(tiers_array2));
      json::Value batch_dominants = json::makeArray();
      auto found = episode.dominant_by_batch.find(batch_id);
      if (found != episode.dominant_by_batch.end()) {
        for (const DominantSample& sample : found->second) {
          batch_dominants.items.push_back(dominantJson(sample));
        }
      }
      json::setMember(item, "dominant_samples", std::move(batch_dominants));
      retest.items.push_back(std::move(item));
    }
  }
  json::setMember(root, "episodes", std::move(episodes));
  json::setMember(root, "retest_batches", std::move(retest));
  return root;
}

std::string certificateLine(const Certificate& cert) {
  std::ostringstream out;
  out << "{\"schema\":" << quoteJson(kSchemaArchive)
      << ",\"certificate_id\":" << quoteJson(cert.certificate_id)
      << ",\"batch_id\":" << quoteJson(cert.batch_id)
      << ",\"sample_id\":" << quoteJson(cert.sample_id)
      << ",\"quality\":" << fmtFixed(cert.quality, 10)
      << ",\"attribution_margin\":" << fmtFixed(cert.margin, 10)
      << ",\"matched_intensity_weight\":" << fmtFixed(cert.coverage, 10)
      << ",\"grade\":" << quoteJson(cert.grade)
      << ",\"attribution\":" << quoteJson(cert.attribution)
      << ",\"decision\":" << quoteJson(cert.decision)
      << ",\"decision_reason\":" << quoteJson(cert.decision_reason)
      << ",\"renorm_corrected\":" << boolJson(cert.renorm_corrected)
      << ",\"renorm_rounds\":" << cert.renorm_rounds
      << ",\"episode_id\":" << quoteJson(cert.episode_id)
      << ",\"config_fingerprint\":" << quoteJson(cert.config_fingerprint)
      << ",\"peak_entry_range\":{\"file\":" << quoteJson(cert.primary_range.file)
      << ",\"round\":" << cert.primary_range.round
      << ",\"entry_start\":" << cert.primary_range.entry_start
      << ",\"entry_end\":" << cert.primary_range.entry_end
      << ",\"entry_count\":" << cert.primary_range.entry_count << "}";
  out << ",\"peak_entry_ranges_by_round\":[";
  for (size_t i = 0; i < cert.ranges_by_round.size(); ++i) {
    const EntryRange& range = cert.ranges_by_round[i];
    if (i) out << ',';
    out << "{\"file\":" << quoteJson(range.file) << ",\"round\":" << range.round
        << ",\"entry_start\":" << range.entry_start << ",\"entry_end\":" << range.entry_end
        << ",\"entry_count\":" << range.entry_count << '}';
  }
  out << "]}";
  return out.str();
}

std::vector<DominantSample> selectDominant(std::vector<DominantSample> samples) {
  std::sort(samples.begin(), samples.end(),
            [](const DominantSample& a, const DominantSample& b) {
              if (a.contribution != b.contribution) return a.contribution > b.contribution;
              return a.sample_id < b.sample_id;
            });
  if (samples.empty()) return samples;
  const double top = samples.front().contribution;
  std::vector<DominantSample> selected;
  for (const DominantSample& sample : samples) {
    if (selected.size() < 12 && sample.contribution >= 0.10 * top) selected.push_back(sample);
  }
  while (selected.size() < std::min<size_t>(5, samples.size())) selected.push_back(samples[selected.size()]);
  return selected;
}

}  // namespace

int runAnalyze(const RunOptions& options) {
  const auto started = std::chrono::steady_clock::now();
  std::string error;

  DatasetManifest manifest;
  if (!DatasetManifest::load(options.dataset_dir, manifest, error)) {
    std::fprintf(stderr, "msmatch: %s\n", error.c_str());
    return 2;
  }
  Config config;
  const std::string config_path = joinPath(options.dataset_dir, manifest.config_path);
  if (!Config::load(config_path, config, error)) {
    std::fprintf(stderr, "msmatch: %s\n", error.c_str());
    return 2;
  }
  Panel panel;
  if (!Panel::load(joinPath(options.dataset_dir, manifest.candidates_path), panel, error)) {
    std::fprintf(stderr, "msmatch: %s\n", error.c_str());
    return 2;
  }

  int max_width = 0;
  for (const TierConfig& tier : config.tiers) max_width = std::max(max_width, tier.halfwidth);
  const std::vector<double> kernel_table = buildKernelTable(max_width, config.sigma);
  const int base_slot = config.tierSlot(0);

  std::vector<int> selected_refs;
  for (int i = 0; i < static_cast<int>(manifest.files.size()); ++i) {
    if (options.only_round < 0 || manifest.files[i].round == options.only_round) {
      selected_refs.push_back(i);
    }
  }
  if (selected_refs.empty()) {
    std::fprintf(stderr, "msmatch: no peak files match round filter\n");
    return 2;
  }

  std::vector<PeakFile> peak_files;
  std::map<std::pair<std::string, int>, int> pfile_index;
  std::map<std::pair<std::string, int>, std::string> file_relative_path;
  size_t total_entries = 0;
  for (int ref_index : selected_refs) {
    const DatasetManifest::FileRef& ref = manifest.files[ref_index];
    PeakFile file;
    const std::string resolved = joinPath(options.dataset_dir, ref.path);
    if (!PeakFile::load(resolved, ref.batch_id, ref.round, file, error)) {
      std::fprintf(stderr, "msmatch: %s\n", error.c_str());
      return 2;
    }
    total_entries += file.entries.size();
    pfile_index[{ref.batch_id, ref.round}] = static_cast<int>(peak_files.size());
    file_relative_path[{ref.batch_id, ref.round}] = ref.path;
    peak_files.push_back(std::move(file));
  }

  std::vector<Job> jobs;
  for (int fi = 0; fi < static_cast<int>(peak_files.size()); ++fi) {
    const PeakFile& file = peak_files[fi];
    for (int bi = 0; bi < static_cast<int>(file.blocks.size()); ++bi) {
      jobs.push_back({fi, bi, file.batch_id, file.round, file.blocks[bi].sample_id});
    }
  }
  std::vector<SampleGrid> grids(jobs.size());

  int worker_count = options.jobs > 0 ? options.jobs
                                     : static_cast<int>(std::thread::hardware_concurrency());
  if (worker_count < 1) worker_count = 1;
  if (static_cast<size_t>(worker_count) > jobs.size()) worker_count = static_cast<int>(jobs.size());
  std::atomic<size_t> next_job{0};
  auto worker_main = [&]() {
    size_t job_index = 0;
    while ((job_index = next_job.fetch_add(1, std::memory_order_relaxed)) < jobs.size()) {
      const Job& job = jobs[job_index];
      const PeakFile& file = peak_files[job.file_index];
      const SampleBlock& block = file.blocks[job.block_index];
      grids[job_index] = computeGrid(file, block, panel, config, kernel_table);
    }
  };
  std::vector<std::thread> workers;
  workers.reserve(static_cast<size_t>(worker_count));
  for (int w = 0; w < worker_count; ++w) workers.emplace_back(worker_main);
  for (std::thread& worker : workers) worker.join();

  ensureDirectory(options.out_dir);
  const std::string results_path = joinPath(options.out_dir, "match_results.jsonl");
  const std::string directions_path = joinPath(options.out_dir, "window_directions.jsonl");
  const std::string renorm_path = joinPath(options.out_dir, "renorm_report.jsonl");
  const std::string details_path = joinPath(options.out_dir, "peak_details.jsonl");

  std::ofstream results_out(results_path, std::ios::binary | std::ios::trunc);
  std::ofstream directions_out(directions_path, std::ios::binary | std::ios::trunc);
  std::ofstream renorm_out(renorm_path, std::ios::binary | std::ios::trunc);
  std::ofstream details_out(details_path, std::ios::binary | std::ios::trunc);
  if (!results_out || !directions_out || !renorm_out || !details_out) {
    std::fprintf(stderr, "msmatch: cannot open output files under %s\n", options.out_dir.c_str());
    return 2;
  }

  std::map<std::pair<std::string, int>, Accumulator> round_drift_acc;
  std::map<std::pair<std::string, std::string>, Accumulator> tier_drift_acc;
  std::map<std::pair<std::string, std::string>, Accumulator> sample_drift_acc;
  std::map<std::string, double> batch_quality_sum;
  std::map<std::string, int> batch_quality_count;
  std::map<std::tuple<std::string, int, std::string>, size_t> grid_index;

  long long result_rows = 0;
  long long renorm_rows = 0;
  for (size_t ji = 0; ji < jobs.size(); ++ji) {
    const SampleGrid& grid = grids[ji];
    grid_index[std::make_tuple(grid.batch_id, grid.round, grid.sample_id)] = ji;
    directions_out << directionRow(grid) << '\n';
    for (const CellResult& cell : grid.cells) {
      results_out << resultRow(grid, cell) << '\n';
      ++result_rows;
      Accumulator& tier_acc = tier_drift_acc[{grid.batch_id, cell.tier}];
      tier_acc.weight += cell.drift_weight;
      tier_acc.sum_we += cell.drift_sum_we;
      tier_acc.sum_we2 += cell.drift_sum_we2;
      if (cell.tier_id == 0) {
        Accumulator& round_acc = round_drift_acc[{grid.batch_id, grid.round}];
        round_acc.weight += cell.drift_weight;
        round_acc.sum_we += cell.drift_sum_we;
        round_acc.sum_we2 += cell.drift_sum_we2;
        Accumulator& sample_acc = sample_drift_acc[{grid.batch_id, grid.sample_id}];
        sample_acc.weight += cell.drift_weight;
        sample_acc.sum_we += cell.drift_sum_we;
        sample_acc.sum_we2 += cell.drift_sum_we2;
        batch_quality_sum[grid.batch_id] += cell.quality;
        ++batch_quality_count[grid.batch_id];
        writePeakDetails(details_out, peak_files[jobs[ji].file_index],
                         peak_files[jobs[ji].file_index].blocks[jobs[ji].block_index],
                         cell, panel, config);
      }
      if (cell.renorm_flag) {
        renorm_out << renormRow(grid, cell) << '\n';
        ++renorm_rows;
      }
    }
  }
  results_out.close();
  directions_out.close();
  renorm_out.close();
  details_out.close();

  const auto finished_compute = std::chrono::steady_clock::now();
  const double elapsed_ms =
      std::chrono::duration<double, std::milli>(finished_compute - started).count();

  if (options.only_round >= 0) {
    json::Value perf = json::makeObject();
    json::setMember(perf, "schema", json::makeString("msmatch/performance/v1"));
    json::setMember(perf, "command", json::makeString("analyze"));
    json::setMember(perf, "only_round", json::makeNumber(options.only_round));
    json::setMember(perf, "elapsed_wall_ms", json::makeNumber(elapsed_ms));
    json::setMember(perf, "peak_rss_kib", json::makeNumber(peakRssKib()));
    json::setMember(perf, "jobs", json::makeNumber(worker_count));
    json::setMember(perf, "sample_records", json::makeNumber(jobs.size()));
    json::setMember(perf, "peak_entries", json::makeNumber(total_entries));
    json::setMember(perf, "result_rows", json::makeNumber(result_rows));
    writeTextFile(joinPath(options.out_dir, "performance.json"), json::dumpPretty(perf), error);
    std::cout << "{\"msmatch\":\"analyze\",\"only_round\":" << options.only_round
              << ",\"samples\":" << jobs.size() << ",\"entries\":" << total_entries
              << ",\"rows\":" << result_rows << ",\"elapsed_ms\":" << fmtFixed(elapsed_ms, 3)
              << ",\"peak_rss_kib\":" << peakRssKib() << ",\"out\":" << quoteJson(options.out_dir)
              << "}\n";
    return 0;
  }

  // ---------- drift report ----------
  DriftReport drift;
  std::map<std::string, int> batch_order;
  for (int i = 0; i < static_cast<int>(manifest.batches.size()); ++i) {
    batch_order[manifest.batches[i]] = i;
  }
  for (const std::string& batch_id : manifest.batches) {
    DriftBatchStat stat;
    stat.batch_id = batch_id;
    stat.order = batch_order[batch_id];
    for (int round : manifest.rounds) {
      auto it = round_drift_acc.find({batch_id, round});
      if (it != round_drift_acc.end() && it->second.weight > 0.0) {
        stat.round_scores[round] = it->second.sum_we / it->second.weight;
      }
    }
    for (const TierConfig& tier : config.tiers) {
      auto it = tier_drift_acc.find({batch_id, tier.name});
      if (it != tier_drift_acc.end() && it->second.weight > 0.0) {
        stat.tier_scores[tier.name] = it->second.sum_we / it->second.weight;
      }
    }
    auto base_it = stat.tier_scores.find("base");
    stat.score_base = base_it == stat.tier_scores.end() ? 0.0 : base_it->second;
    int agreeing = 0;
    const int sign_score = stat.score_base > 0 ? 1 : (stat.score_base < 0 ? -1 : 0);
    const double round_threshold = config.drift.min_shift * 0.7;
    for (const auto& [round, score] : stat.round_scores) {
      int sign = score > 0 ? 1 : (score < 0 ? -1 : 0);
      if (std::abs(score) >= round_threshold && sign == sign_score) ++agreeing;
    }
    int required_rounds = std::max(1, static_cast<int>(
                                         std::ceil(config.drift.consensus_fraction *
                                                   static_cast<double>(manifest.rounds.size()))));
    stat.drifted = std::abs(stat.score_base) >= config.drift.min_shift &&
                   agreeing >= required_rounds && sign_score != 0;
    stat.direction = stat.drifted ? sign_score : 0;
    drift.batches.push_back(std::move(stat));
  }

  auto linearSlope = [](const std::vector<double>& xs, const std::vector<double>& ys) {
    const size_t n = xs.size();
    if (n < 2) return 0.0;
    double mean_x = std::accumulate(xs.begin(), xs.end(), 0.0) / static_cast<double>(n);
    double mean_y = std::accumulate(ys.begin(), ys.end(), 0.0) / static_cast<double>(n);
    double numerator = 0.0, denominator = 0.0;
    for (size_t i = 0; i < n; ++i) {
      numerator += (xs[i] - mean_x) * (ys[i] - mean_y);
      denominator += (xs[i] - mean_x) * (xs[i] - mean_x);
    }
    return denominator > 0.0 ? numerator / denominator : 0.0;
  };
  std::vector<double> order_x;
  std::vector<double> shift_y;
  std::vector<double> quality_y;
  std::vector<double> stable_order_x;
  std::vector<double> stable_shift_y;
  std::vector<double> stable_quality_y;
  for (const DriftBatchStat& stat : drift.batches) {
    order_x.push_back(static_cast<double>(stat.order));
    shift_y.push_back(stat.score_base);
    auto count_it = batch_quality_count.find(stat.batch_id);
    auto sum_it = batch_quality_sum.find(stat.batch_id);
    double mean_quality = 0.0;
    if (count_it != batch_quality_count.end() && count_it->second > 0 &&
        sum_it != batch_quality_sum.end()) {
      mean_quality = sum_it->second / count_it->second;
    }
    quality_y.push_back(mean_quality);
    if (!stat.drifted) {
      stable_order_x.push_back(static_cast<double>(stat.order));
      stable_shift_y.push_back(stat.score_base);
      stable_quality_y.push_back(mean_quality);
    }
  }
  drift.global_shift_slope = linearSlope(stable_order_x, stable_shift_y);
  drift.global_quality_slope = linearSlope(stable_order_x, stable_quality_y);
  if (!quality_y.empty()) {
    drift.quality_first = quality_y.front();
    drift.quality_last = quality_y.back();
  }

  for (int i = 0; i < static_cast<int>(drift.batches.size());) {
    if (!drift.batches[i].drifted) {
      ++i;
      continue;
    }
    int start = i;
    while (i < static_cast<int>(drift.batches.size()) && drift.batches[i].drifted) ++i;
    int end = i - 1;
    DriftEpisode episode;
    episode.episode_id = "DRIFT-E" +
                         std::string(2 - std::to_string(drift.episodes.size() + 1).size(), '0') +
                         std::to_string(drift.episodes.size() + 1);
    int direction_sum = 0;
    for (int b = start; b <= end; ++b) {
      const DriftBatchStat& stat = drift.batches[b];
      episode.batch_ids.push_back(stat.batch_id);
      episode.batch_orders.push_back(stat.order);
      direction_sum += stat.direction;
    }
    episode.batch_start = drift.batches[start].batch_id;
    episode.batch_end = drift.batches[end].batch_id;
    episode.direction = direction_sum >= 0 ? 1 : -1;

    for (int round : manifest.rounds) {
      double weight = 0.0, sum_we = 0.0;
      for (int b = start; b <= end; ++b) {
        auto it = round_drift_acc.find({drift.batches[b].batch_id, round});
        if (it == round_drift_acc.end()) continue;
        weight += it->second.weight;
        sum_we += it->second.sum_we;
      }
      if (weight > 0.0) {
        double shift = sum_we / weight;
        int sign = shift > 0 ? 1 : (shift < 0 ? -1 : 0);
        if (std::abs(shift) >= config.drift.min_shift * 0.7 && sign == episode.direction) {
          episode.rounds_covered.push_back(round);
        }
      }
    }
    for (const TierConfig& tier : config.tiers) {
      double weight = 0.0, sum_we = 0.0;
      for (int b = start; b <= end; ++b) {
        auto it = tier_drift_acc.find({drift.batches[b].batch_id, tier.name});
        if (it == tier_drift_acc.end()) continue;
        weight += it->second.weight;
        sum_we += it->second.sum_we;
      }
      if (weight > 0.0 && std::abs(sum_we / weight) >= config.drift.min_shift) {
        episode.tiers_covered.push_back(tier.name);
      }
    }
    std::vector<DominantSample> episode_samples;
    for (const auto& [key, acc] : sample_drift_acc) {
      const std::string& batch_id = key.first;
      if (std::find(episode.batch_ids.begin(), episode.batch_ids.end(), batch_id) ==
          episode.batch_ids.end()) {
        continue;
      }
      episode_samples.push_back({key.second, acc.sum_we2, acc.weight});
    }
    episode.dominant_samples = selectDominant(std::move(episode_samples));
    for (const std::string& batch_id : episode.batch_ids) {
      std::vector<DominantSample> batch_samples;
      for (const auto& [key, acc] : sample_drift_acc) {
        if (key.first == batch_id) {
          batch_samples.push_back({key.second, acc.sum_we2, acc.weight});
        }
      }
      episode.dominant_by_batch[batch_id] = selectDominant(std::move(batch_samples));
    }
    drift.episodes.push_back(std::move(episode));
  }

  std::string drift_json = json::dumpPretty(driftReportJson(drift));
  if (!writeTextFile(joinPath(options.out_dir, "drift_report.json"), drift_json, error)) {
    std::fprintf(stderr, "msmatch: %s\n", error.c_str());
    return 2;
  }

  // ---------- signed archive ----------
  const std::string config_bytes = readFileToString(config_path, error);
  char fingerprint_buffer[32];
  std::snprintf(fingerprint_buffer, sizeof(fingerprint_buffer), "%016llx",
                static_cast<unsigned long long>(fnv1a64(config_bytes)));
  const std::string config_fingerprint = fingerprint_buffer;

  std::map<std::string, const DriftEpisode*> batch_episode;
  for (const DriftEpisode& episode : drift.episodes) {
    for (const std::string& batch_id : episode.batch_ids) batch_episode[batch_id] = &episode;
  }

  const int canonical_round = manifest.rounds.front();
  ensureDirectory(joinPath(options.out_dir, "archive"));
  std::ofstream archive_out(joinThree(options.out_dir, "archive", "archive.jsonl"),
                            std::ios::binary | std::ios::trunc);
  if (!archive_out) {
    std::fprintf(stderr, "msmatch: cannot write archive\n");
    return 2;
  }
  json::Value index_root = json::makeObject();
  json::setMember(index_root, "schema", json::makeString("msmatch/archive-index/v1"));
  json::setMember(index_root, "kernel", json::makeString(kKernelVersion));
  json::setMember(index_root, "config_fingerprint", json::makeString(config_fingerprint));
  json::Value index_keys = json::makeArray();
  long long certificate_count = 0;

  for (const std::string& batch_id : manifest.batches) {
    auto r0_it = pfile_index.find({batch_id, canonical_round});
    if (r0_it == pfile_index.end()) continue;
    const PeakFile& canonical_file = peak_files[r0_it->second];
    for (const SampleBlock& block : canonical_file.blocks) {
      Certificate cert;
      cert.certificate_id = "CERT/" + batch_id + "/" + block.sample_id;
      cert.batch_id = batch_id;
      cert.sample_id = block.sample_id;
      cert.config_fingerprint = config_fingerprint;

      std::array<double, 5> qualities{};
      std::array<double, 5> margins{};
      std::array<double, 5> coverages{};
      std::map<std::string, int> attribution_votes;
      int round_index = 0;
      int peak_count = block.count;
      for (int round : manifest.rounds) {
        auto grid_it = grid_index.find(std::make_tuple(batch_id, round, block.sample_id));
        if (grid_it == grid_index.end()) continue;
        const SampleGrid& grid = grids[grid_it->second];
        const CellResult& base_cell = grid.cells[base_slot];
        if (round_index < 5) {
          qualities[round_index] = base_cell.quality;
          margins[round_index] = base_cell.attribution_margin;
          coverages[round_index] = base_cell.matched_intensity_weight;
        }
        ++attribution_votes[base_cell.attribution];
        if (base_cell.renorm_flag) ++cert.renorm_rounds;
        ++round_index;

        EntryRange range;
        auto pf_it = pfile_index.find({batch_id, round});
        if (pf_it != pfile_index.end()) {
          const PeakFile& round_file = peak_files[pf_it->second];
          const SampleBlock* round_block = round_file.findBlock(block.sample_id);
          if (round_block != nullptr) {
            range.file = file_relative_path[{batch_id, round}];
            range.round = round;
            range.entry_start = round_block->entry_start;
            range.entry_end = round_block->entry_end;
            range.entry_count = static_cast<int>(round_block->count);
            cert.ranges_by_round.push_back(range);
            if (round == canonical_round) cert.primary_range = range;
          }
        }
      }
      const int aggregated_rounds = std::min(round_index, 5);
      if (aggregated_rounds > 0) {
        std::array<double, 5> q{};
        std::array<double, 5> m{};
        std::array<double, 5> c{};
        for (int i = 0; i < aggregated_rounds; ++i) {
          q[i] = qualities[i];
          m[i] = margins[i];
          c[i] = coverages[i];
        }
        if (aggregated_rounds < 5) {
          for (int i = aggregated_rounds; i < 5; ++i) {
            q[i] = q[0];
            m[i] = m[0];
            c[i] = c[0];
          }
        }
        cert.quality = medianOfFive(q);
        cert.margin = medianOfFive(m);
        cert.coverage = medianOfFive(c);
      }
      std::string best_attribution;
      int best_votes = -1;
      for (const auto& [attribution, votes] : attribution_votes) {
        if (votes > best_votes || (votes == best_votes && attribution < best_attribution)) {
          best_votes = votes;
          best_attribution = attribution;
        }
      }
      cert.attribution = best_attribution;
      cert.grade = gradeFor(cert.quality, cert.margin, cert.coverage, peak_count, config.grade);
      cert.renorm_corrected = cert.renorm_rounds > 0;

      auto episode_it = batch_episode.find(batch_id);
      if (episode_it != batch_episode.end()) {
        cert.episode_id = episode_it->second->episode_id;
        cert.decision = "RETEST_DRIFT";
        cert.decision_reason = "batch belongs to detected drift interval " +
                                episode_it->second->episode_id + " (" +
                                episode_it->second->batch_start + ".." +
                                episode_it->second->batch_end + ")";
      } else if (cert.grade == "C" || cert.grade == "D") {
        cert.decision = "RETEST_GRADE";
        cert.decision_reason = "aggregated confidence grade " + cert.grade +
                               " below signing threshold";
      } else {
        cert.decision = "ISSUE";
        cert.decision_reason = "grade " + cert.grade + " and no active drift interval";
      }

      archive_out << certificateLine(cert) << '\n';
      ++certificate_count;
      json::Value key = json::makeObject();
      json::setMember(key, "batch_id", json::makeString(cert.batch_id));
      json::setMember(key, "sample_id", json::makeString(cert.sample_id));
      json::setMember(key, "certificate_id", json::makeString(cert.certificate_id));
      json::setMember(key, "grade", json::makeString(cert.grade));
      json::setMember(key, "decision", json::makeString(cert.decision));
      json::setMember(key, "episode_id", json::makeString(cert.episode_id));
      index_keys.items.push_back(std::move(key));
    }
  }
  archive_out.close();
  json::setMember(index_root, "certificate_count", json::makeNumber(certificate_count));
  json::setMember(index_root, "keys", std::move(index_keys));
  writeTextFile(joinThree(options.out_dir, "archive", "index.json"),
                json::dumpPretty(index_root), error);

  const auto finished = std::chrono::steady_clock::now();
  const double total_elapsed_ms =
      std::chrono::duration<double, std::milli>(finished - started).count();
  json::Value perf = json::makeObject();
  json::setMember(perf, "schema", json::makeString("msmatch/performance/v1"));
  json::setMember(perf, "command", json::makeString("analyze-full"));
  json::setMember(perf, "elapsed_wall_ms", json::makeNumber(total_elapsed_ms));
  json::setMember(perf, "peak_rss_kib", json::makeNumber(peakRssKib()));
  json::setMember(perf, "jobs", json::makeNumber(worker_count));
  json::setMember(perf, "hardware_concurrency",
                  json::makeNumber(std::thread::hardware_concurrency()));
  json::setMember(perf, "batches", json::makeNumber(manifest.batches.size()));
  json::setMember(perf, "rounds", json::makeNumber(manifest.rounds.size()));
  json::setMember(perf, "peak_files", json::makeNumber(peak_files.size()));
  json::setMember(perf, "sample_records", json::makeNumber(jobs.size()));
  json::setMember(perf, "peak_entries", json::makeNumber(total_entries));
  json::setMember(perf, "result_rows", json::makeNumber(result_rows));
  json::setMember(perf, "renorm_rows", json::makeNumber(renorm_rows));
  json::setMember(perf, "certificates", json::makeNumber(certificate_count));
  writeTextFile(joinPath(options.out_dir, "performance.json"), json::dumpPretty(perf), error);

  std::cout << "{\"msmatch\":\"analyze-full\",\"batches\":" << manifest.batches.size()
            << ",\"rounds\":" << manifest.rounds.size() << ",\"samples\":" << jobs.size()
            << ",\"entries\":" << total_entries << ",\"rows\":" << result_rows
            << ",\"episodes\":" << drift.episodes.size()
            << ",\"certificates\":" << certificate_count
            << ",\"elapsed_ms\":" << fmtFixed(total_elapsed_ms, 3)
            << ",\"peak_rss_kib\":" << peakRssKib() << ",\"out\":" << quoteJson(options.out_dir)
            << "}\n";
  return 0;
}

int runMatchFile(const std::string& peaks_path, const std::string& candidates_path,
                 const std::string& config_path, const std::string& out_path,
                 const std::string& batch_id, int round) {
  std::string error;
  Config config;
  if (!Config::load(config_path, config, error)) {
    std::fprintf(stderr, "msmatch: %s\n", error.c_str());
    return 2;
  }
  Panel panel;
  if (!Panel::load(candidates_path, panel, error)) {
    std::fprintf(stderr, "msmatch: %s\n", error.c_str());
    return 2;
  }
  PeakFile file;
  if (!PeakFile::load(peaks_path, batch_id, round, file, error)) {
    std::fprintf(stderr, "msmatch: %s\n", error.c_str());
    return 2;
  }
  int max_width = 0;
  for (const TierConfig& tier : config.tiers) max_width = std::max(max_width, tier.halfwidth);
  const std::vector<double> table = buildKernelTable(max_width, config.sigma);
  std::ofstream out(out_path, std::ios::binary | std::ios::trunc);
  if (!out) {
    std::fprintf(stderr, "msmatch: cannot write %s\n", out_path.c_str());
    return 2;
  }
  for (const SampleBlock& block : file.blocks) {
    SampleGrid grid = computeGrid(file, block, panel, config, table);
    for (const CellResult& cell : grid.cells) out << resultRow(grid, cell) << '\n';
  }
  out.close();
  std::cout << "{\"msmatch\":\"match-file\",\"samples\":" << file.blocks.size()
            << ",\"entries\":" << file.entries.size() << ",\"out\":" << quoteJson(out_path)
            << "}\n";
  return 0;
}

int runQuery(const std::string& archive_path, const std::string& sample_id,
             const std::string& batch_id) {
  std::string path = archive_path;
  struct stat status {};
  if (::stat(path.c_str(), &status) == 0 && S_ISDIR(status.st_mode)) {
    path = joinPath(path, "archive.jsonl");
  }
  std::ifstream input(path, std::ios::binary);
  if (!input) {
    std::fprintf(stderr, "msmatch: cannot open archive: %s\n", path.c_str());
    return 2;
  }
  std::string line;
  while (std::getline(input, line)) {
    if (line.empty()) continue;
    json::Value record;
    std::string error;
    if (!json::parseText(line, record, error)) continue;
    if (record.at("batch_id").asString() == batch_id &&
        record.at("sample_id").asString() == sample_id) {
      std::cout << json::dumpPretty(record);
      return 0;
    }
  }
  std::fprintf(stderr,
               "{\"error\":\"certificate not found\",\"batch_id\":\"%s\",\"sample_id\":\"%s\"}\n",
               batch_id.c_str(), sample_id.c_str());
  return 2;
}

}  // namespace msmatch
