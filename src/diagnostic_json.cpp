#include "acoustic/diagnostic.hpp"

#include <fstream>
#include <iomanip>
#include <sstream>
#include <string>

namespace acoustic {

namespace {

Json quantileJson(const QuantileReport& report) {
  Json value = Json::object();
  value["defined"] = report.defined;
  value["sample_size"] = static_cast<long long>(report.sample_size);
  value["q05"] = report.q05;
  value["q25"] = report.q25;
  value["q50"] = report.q50;
  value["q75"] = report.q75;
  value["q95"] = report.q95;
  value["method"] = report.method;
  value["note"] = report.note;
  return value;
}

Json contributionJson(const SliceContribution& contribution) {
  Json value = Json::object();
  value["site_type"] = contribution.site_type;
  value["time_band"] = contribution.time_band;
  value["slice_id"] = contribution.slice_id;
  value["round"] = contribution.round;
  value["target_weight"] = contribution.target_weight;
  value["raw_ratio"] = contribution.raw_ratio;
  value["corrected_ratio"] = contribution.corrected_ratio;
  value["correction_scale"] = contribution.correction_scale;
  value["rare_calls"] = contribution.rare_calls;
  value["total_calls"] = contribution.total_calls;
  value["adjusted_rare"] = contribution.adjusted_rare;
  value["contribution_weight"] = contribution.contribution_weight;
  value["weighted_contribution"] = contribution.weighted_contribution;
  value["baseline_rate"] = contribution.baseline_rate;
  value["post_rate"] = contribution.post_rate;
  value["shift_pp"] = contribution.shift_pp;
  value["likelihood_gain"] = contribution.likelihood_gain;
  value["responsibility_score"] = contribution.responsibility_score;
  value["slice_drift_detected"] = contribution.slice_drift_detected;
  value["round_scope"] = contribution.round_scope;
  value["evidence"] = contribution.evidence;
  return value;
}

Json schemeEstimateJson(const SchemeRoundEstimate& estimate) {
  Json value = Json::object();
  value["scheme_id"] = estimate.scheme_id;
  value["raw_ratio"] = estimate.raw_ratio;
  value["corrected_ratio"] = estimate.corrected_ratio;
  value["correction_scale"] = estimate.correction_scale;
  value["adjusted_rare"] = estimate.adjusted_rare;
  value["effective_total"] = estimate.effective_total;
  value["measurable"] = estimate.measurable;
  return value;
}

Json roundEstimateJson(const RoundEstimate& estimate) {
  Json value = Json::object();
  value["round"] = estimate.round;
  value["site_type"] = estimate.site_type;
  value["raw_ratio"] = estimate.raw_ratio;
  value["estimate"] = estimate.estimate;
  value["corrected_ratio"] = estimate.corrected_ratio;
  value["stabilized_ratio"] = estimate.stabilized_ratio;
  value["correction_scale"] = estimate.correction_scale;
  value["rare_calls"] = estimate.rare_calls;
  value["total_calls"] = estimate.total_calls;
  value["adjusted_rare"] = estimate.adjusted_rare;
  value["effective_total"] = estimate.effective_total;
  value["cell_count"] = estimate.cell_count;
  value["row_count"] = estimate.row_count;
  value["station_count"] = estimate.station_count;
  value["measurable"] = estimate.measurable;
  value["imputed"] = estimate.imputed;
  value["determinability"] = estimate.determinability;
  value["acceptable"] = estimate.acceptable;
  value["acceptance_status"] = estimate.acceptance_status;
  value["stability_coefficient"] = estimate.stability_coefficient;
  value["robust_z"] = estimate.robust_z;
  value["scheme_range"] = estimate.scheme_range;
  value["scheme_cv"] = estimate.scheme_cv;
  Json schemes = Json::array();
  for (const auto& scheme : estimate.scheme_values) schemes.push(schemeEstimateJson(scheme));
  value["scheme_estimates"] = schemes;
  value["scheme_quantiles"] = quantileJson(estimate.scheme_quantiles);
  return value;
}

Json siteSeriesJson(const SiteSeries& series) {
  Json value = Json::object();
  value["site_type"] = series.site_type;
  Json slices = Json::array();
  for (const auto& slice : series.slices) slices.push(slice);
  value["slices"] = slices;
  Json rounds = Json::array();
  for (const auto& estimate : series.rounds) rounds.push(roundEstimateJson(estimate));
  value["rounds"] = rounds;
  value["estimate_quantiles"] = quantileJson(series.estimate_quantiles);
  return value;
}

Json driftEventJson(const DriftEvent& event) {
  Json value = Json::object();
  value["drift_id"] = event.drift_id;
  value["site_type"] = event.site_type;
  value["first_round"] = event.first_round;
  value["last_round"] = event.last_round;
  value["direction"] = event.direction;
  value["pre_rate"] = event.pre_rate;
  value["post_rate"] = event.post_rate;
  value["effect_pp"] = event.effect_pp;
  value["likelihood_gain"] = event.likelihood_gain;
  value["confidence"] = event.confidence;
  Json slices = Json::array();
  for (const auto& slice : event.responsible_slices) slices.push(slice);
  value["responsible_slices"] = slices;
  Json contributions = Json::array();
  for (const auto& contribution : event.contributions)
    contributions.push(contributionJson(contribution));
  value["contributions"] = contributions;
  value["basis"] = event.basis;
  return value;
}

Json roundAccountJson(const RoundAccount& account) {
  Json value = Json::object();
  value["round"] = account.round;
  value["site_type"] = account.site_type;
  value["round_status"] = account.round_status;
  value["drift_id"] = account.drift_id;
  value["site_raw_ratio"] = account.site_raw_ratio;
  value["site_corrected_ratio"] = account.site_corrected_ratio;
  value["stability_coefficient"] = account.stability_coefficient;
  Json slices = Json::array();
  for (const auto& slice : account.slices) slices.push(contributionJson(slice));
  value["slice_contributions"] = slices;
  value["basis"] = account.basis;
  return value;
}

Json delayAttributionJson(const DelayAttribution& attribution) {
  Json value = Json::object();
  value["slice_id"] = attribution.slice_id;
  value["site_type"] = attribution.site_type;
  value["time_band"] = attribution.time_band;
  value["delay_ms"] = attribution.delay_ms;
  value["mechanism"] = attribution.mechanism;
  Json rounds = Json::array();
  for (int round : attribution.affected_rounds) rounds.push(round);
  value["affected_rounds"] = rounds;
  value["start_round"] = attribution.start_round;
  value["end_round"] = attribution.end_round;
  value["naive_early_rate"] = attribution.naive_early_rate;
  value["corrected_rate"] = attribution.corrected_rate;
  value["estimated_underestimation_pp"] = attribution.estimated_underestimation_pp;
  value["correction_scale"] = attribution.correction_scale;
  value["backfill_share"] = attribution.backfill_share;
  value["confidence"] = attribution.confidence;
  value["classification"] = attribution.classification;
  value["evidence"] = attribution.evidence;
  return value;
}

Json representativenessJson(const RepresentativenessAttribution& attribution) {
  Json value = Json::object();
  value["slice_id"] = attribution.slice_id;
  value["site_type"] = attribution.site_type;
  value["time_band"] = attribution.time_band;
  value["target_weight"] = attribution.target_weight;
  value["observed_weight"] = attribution.observed_weight;
  value["weight_gap"] = attribution.weight_gap;
  value["weighted_rate"] = attribution.weighted_rate;
  value["pooled_rate"] = attribution.pooled_rate;
  value["composition_bias_pp"] = attribution.composition_bias_pp;
  Json rounds = Json::array();
  for (int round : attribution.affected_rounds) rounds.push(round);
  value["affected_rounds"] = rounds;
  value["start_round"] = attribution.start_round;
  value["end_round"] = attribution.end_round;
  value["mechanism"] = attribution.mechanism;
  value["evidence"] = attribution.evidence;
  return value;
}

Json recollectJson(const RecollectItem& item) {
  Json value = Json::object();
  value["site_type"] = item.site_type;
  Json slices = Json::array();
  for (const auto& slice : item.slices) slices.push(slice);
  value["slices"] = slices;
  value["priority"] = item.priority;
  Json rounds = Json::array();
  for (int round : item.rounds) rounds.push(round);
  value["rounds"] = rounds;
  Json reasons = Json::array();
  for (const auto& reason : item.reasons) reasons.push(reason);
  value["reasons"] = reasons;
  value["action"] = item.action;
  return value;
}

}  // namespace

Json resultToJson(const DiagnosticResult& result) {
  Json root = Json::object();
  root["schema_version"] = result.schema_version;
  root["generated_by"] = result.generated_by;
  root["input_digest"] = result.input_digest;
  root["scheme_digest"] = result.scheme_digest;

  Json rounds = Json::array();
  for (int round : result.rounds) rounds.push(round);
  root["rounds"] = rounds;
  Json sites = Json::array();
  for (const auto& site : result.site_types) sites.push(site);
  root["site_types"] = sites;
  Json bands = Json::array();
  for (const auto& band : result.time_bands) bands.push(band);
  root["time_bands"] = bands;
  Json slices = Json::array();
  for (const auto& slice : result.slice_ids) slices.push(slice);
  root["slice_ids"] = slices;

  Json schemes = Json::array();
  for (const Scheme& scheme : result.schemes) {
    Json item = Json::object();
    item["scheme_id"] = scheme.id;
    item["stratification"] = scheme.stratification;
    item["round_order"] = scheme.round_order;
    item["weight_mode"] = scheme.weight_mode;
    item["description"] = scheme.description;
    schemes.push(item);
  }
  root["schemes"] = schemes;

  Json series = Json::array();
  for (const SiteSeries& site : result.site_series) series.push(siteSeriesJson(site));
  root["site_series"] = series;

  Json events = Json::array();
  for (const DriftEvent& event : result.drift_events) events.push(driftEventJson(event));
  root["drift_events"] = events;

  Json accounts = Json::array();
  for (const RoundAccount& account : result.round_accounts)
    accounts.push(roundAccountJson(account));
  root["round_accounts"] = accounts;

  Json delays = Json::array();
  for (const DelayAttribution& attribution : result.delay_attributions)
    delays.push(delayAttributionJson(attribution));
  root["delay_attributions"] = delays;

  Json representations = Json::array();
  for (const RepresentativenessAttribution& attribution :
       result.representativeness_attributions) {
    representations.push(representativenessJson(attribution));
  }
  root["representativeness_attributions"] = representations;

  Json recollect = Json::array();
  for (const RecollectItem& item : result.recollect_list) recollect.push(recollectJson(item));
  root["recollect_list"] = recollect;

  Json intervals = Json::array();
  for (const AcceptanceInterval& interval : result.acceptable_intervals) {
    Json item = Json::object();
    item["site_type"] = interval.site_type;
    item["start_round"] = interval.start_round;
    item["end_round"] = interval.end_round;
    item["round_count"] = interval.round_count;
    item["status"] = interval.status;
    intervals.push(item);
  }
  root["acceptable_intervals"] = intervals;

  Json edge = Json::object();
  edge["completed"] = result.edge.completed;
  edge["round_count"] = result.edge.round_count;
  edge["catalog_slice_count"] = result.edge.catalog_slice_count;
  edge["observed_cell_count"] = result.edge.observed_cell_count;
  edge["zero_season_sites"] = result.edge.zero_season_sites;
  edge["zero_total_rounds"] = result.edge.zero_total_rounds;
  edge["single_observation_slices"] = result.edge.single_observation_slices;
  Json notes = Json::array();
  for (const std::string& note : result.edge.notes) notes.push(note);
  edge["notes"] = notes;
  root["edge_diagnosis"] = edge;

  Json runtime = Json::object();
  runtime["wall_seconds"] = result.runtime.wall_seconds;
  runtime["peak_rss_kb"] = result.runtime.peak_rss_kb;
  runtime["peak_rss_mib"] = static_cast<double>(result.runtime.peak_rss_kb) / 1024.0;
  runtime["input_rows"] = static_cast<long long>(result.runtime.input_rows);
  runtime["cell_count"] = static_cast<long long>(result.runtime.cell_count);
  runtime["scheme_count"] = result.runtime.scheme_count;
  root["runtime"] = runtime;

  Json warnings = Json::array();
  for (const std::string& warning : result.warnings) warnings.push(warning);
  root["warnings"] = warnings;
  return root;
}

namespace {

void writeIndent(std::ostream& output, int level) {
  output << std::string(static_cast<size_t>(level * 2), ' ');
}

void writeJsonString(std::ostream& output, const std::string& value) {
  output << '"' << Json::escapeString(value) << '"';
}

void writeJsonDouble(std::ostream& output, double value) {
  std::ostringstream buffer;
  buffer << std::setprecision(15) << value;
  output << buffer.str();
}

void writeKey(std::ostream& output, const std::string& key, int level) {
  writeIndent(output, level);
  writeJsonString(output, key);
  output << ": ";
}

void writeQuantileStream(std::ostream& output, const QuantileReport& report, int level) {
  output << "{\n";
  writeKey(output, "defined", level + 1); output << (report.defined ? "true" : "false") << ",\n";
  writeKey(output, "sample_size", level + 1); output << report.sample_size << ",\n";
  writeKey(output, "q05", level + 1); writeJsonDouble(output, report.q05); output << ",\n";
  writeKey(output, "q25", level + 1); writeJsonDouble(output, report.q25); output << ",\n";
  writeKey(output, "q50", level + 1); writeJsonDouble(output, report.q50); output << ",\n";
  writeKey(output, "q75", level + 1); writeJsonDouble(output, report.q75); output << ",\n";
  writeKey(output, "q95", level + 1); writeJsonDouble(output, report.q95); output << ",\n";
  writeKey(output, "method", level + 1); writeJsonString(output, report.method); output << ",\n";
  writeKey(output, "note", level + 1); writeJsonString(output, report.note); output << '\n';
  writeIndent(output, level); output << '}';
}

void writeContributionStream(std::ostream& output, const SliceContribution& c, int level) {
  output << "{\n";
  writeKey(output, "site_type", level + 1); writeJsonString(output, c.site_type); output << ",\n";
  writeKey(output, "time_band", level + 1); writeJsonString(output, c.time_band); output << ",\n";
  writeKey(output, "slice_id", level + 1); writeJsonString(output, c.slice_id); output << ",\n";
  writeKey(output, "round", level + 1); output << c.round << ",\n";
  writeKey(output, "target_weight", level + 1); writeJsonDouble(output, c.target_weight); output << ",\n";
  writeKey(output, "raw_ratio", level + 1); writeJsonDouble(output, c.raw_ratio); output << ",\n";
  writeKey(output, "corrected_ratio", level + 1); writeJsonDouble(output, c.corrected_ratio); output << ",\n";
  writeKey(output, "correction_scale", level + 1); writeJsonDouble(output, c.correction_scale); output << ",\n";
  writeKey(output, "rare_calls", level + 1); output << c.rare_calls << ",\n";
  writeKey(output, "total_calls", level + 1); output << c.total_calls << ",\n";
  writeKey(output, "adjusted_rare", level + 1); writeJsonDouble(output, c.adjusted_rare); output << ",\n";
  writeKey(output, "contribution_weight", level + 1); writeJsonDouble(output, c.contribution_weight); output << ",\n";
  writeKey(output, "weighted_contribution", level + 1); writeJsonDouble(output, c.weighted_contribution); output << ",\n";
  writeKey(output, "baseline_rate", level + 1); writeJsonDouble(output, c.baseline_rate); output << ",\n";
  writeKey(output, "post_rate", level + 1); writeJsonDouble(output, c.post_rate); output << ",\n";
  writeKey(output, "shift_pp", level + 1); writeJsonDouble(output, c.shift_pp); output << ",\n";
  writeKey(output, "likelihood_gain", level + 1); writeJsonDouble(output, c.likelihood_gain); output << ",\n";
  writeKey(output, "responsibility_score", level + 1); writeJsonDouble(output, c.responsibility_score); output << ",\n";
  writeKey(output, "slice_drift_detected", level + 1); output << (c.slice_drift_detected ? "true" : "false") << ",\n";
  writeKey(output, "round_scope", level + 1); writeJsonString(output, c.round_scope); output << ",\n";
  writeKey(output, "evidence", level + 1); writeJsonString(output, c.evidence); output << '\n';
  writeIndent(output, level); output << '}';
}

void writeSchemeEstimateStream(std::ostream& output, const SchemeRoundEstimate& e, int level) {
  output << "{\n";
  writeKey(output, "scheme_id", level + 1); writeJsonString(output, e.scheme_id); output << ",\n";
  writeKey(output, "raw_ratio", level + 1); writeJsonDouble(output, e.raw_ratio); output << ",\n";
  writeKey(output, "corrected_ratio", level + 1); writeJsonDouble(output, e.corrected_ratio); output << ",\n";
  writeKey(output, "correction_scale", level + 1); writeJsonDouble(output, e.correction_scale); output << ",\n";
  writeKey(output, "adjusted_rare", level + 1); writeJsonDouble(output, e.adjusted_rare); output << ",\n";
  writeKey(output, "effective_total", level + 1); writeJsonDouble(output, e.effective_total); output << ",\n";
  writeKey(output, "measurable", level + 1); output << (e.measurable ? "true" : "false") << '\n';
  writeIndent(output, level); output << '}';
}

void writeRoundEstimateStream(std::ostream& output, const RoundEstimate& e, int level) {
  output << "{\n";
  writeKey(output, "round", level + 1); output << e.round << ",\n";
  writeKey(output, "site_type", level + 1); writeJsonString(output, e.site_type); output << ",\n";
  writeKey(output, "raw_ratio", level + 1); writeJsonDouble(output, e.raw_ratio); output << ",\n";
  writeKey(output, "estimate", level + 1); writeJsonDouble(output, e.estimate); output << ",\n";
  writeKey(output, "corrected_ratio", level + 1); writeJsonDouble(output, e.corrected_ratio); output << ",\n";
  writeKey(output, "stabilized_ratio", level + 1); writeJsonDouble(output, e.stabilized_ratio); output << ",\n";
  writeKey(output, "correction_scale", level + 1); writeJsonDouble(output, e.correction_scale); output << ",\n";
  writeKey(output, "rare_calls", level + 1); output << e.rare_calls << ",\n";
  writeKey(output, "total_calls", level + 1); output << e.total_calls << ",\n";
  writeKey(output, "adjusted_rare", level + 1); writeJsonDouble(output, e.adjusted_rare); output << ",\n";
  writeKey(output, "effective_total", level + 1); writeJsonDouble(output, e.effective_total); output << ",\n";
  writeKey(output, "cell_count", level + 1); output << e.cell_count << ",\n";
  writeKey(output, "row_count", level + 1); output << e.row_count << ",\n";
  writeKey(output, "station_count", level + 1); output << e.station_count << ",\n";
  writeKey(output, "measurable", level + 1); output << (e.measurable ? "true" : "false") << ",\n";
  writeKey(output, "imputed", level + 1); output << (e.imputed ? "true" : "false") << ",\n";
  writeKey(output, "determinability", level + 1); writeJsonString(output, e.determinability); output << ",\n";
  writeKey(output, "acceptable", level + 1); output << (e.acceptable ? "true" : "false") << ",\n";
  writeKey(output, "acceptance_status", level + 1); writeJsonString(output, e.acceptance_status); output << ",\n";
  writeKey(output, "stability_coefficient", level + 1); writeJsonDouble(output, e.stability_coefficient); output << ",\n";
  writeKey(output, "robust_z", level + 1); writeJsonDouble(output, e.robust_z); output << ",\n";
  writeKey(output, "scheme_range", level + 1); writeJsonDouble(output, e.scheme_range); output << ",\n";
  writeKey(output, "scheme_cv", level + 1); writeJsonDouble(output, e.scheme_cv); output << ",\n";
  writeKey(output, "scheme_estimates", level + 1); output << "[\n";
  for (size_t i = 0; i < e.scheme_values.size(); ++i) {
    writeIndent(output, level + 2);
    writeSchemeEstimateStream(output, e.scheme_values[i], level + 2);
    if (i + 1 < e.scheme_values.size()) output << ',';
    output << '\n';
  }
  writeIndent(output, level + 1); output << "],\n";
  writeKey(output, "scheme_quantiles", level + 1); writeQuantileStream(output, e.scheme_quantiles, level + 1); output << '\n';
  writeIndent(output, level); output << '}';
}

void writeSiteSeriesStream(std::ostream& output, const SiteSeries& series, int level) {
  output << "{\n";
  writeKey(output, "site_type", level + 1); writeJsonString(output, series.site_type); output << ",\n";
  writeKey(output, "slices", level + 1); output << '[';
  for (size_t i = 0; i < series.slices.size(); ++i) {
    if (i) output << ',';
    writeJsonString(output, series.slices[i]);
  }
  output << "],\n";
  writeKey(output, "rounds", level + 1); output << "[\n";
  for (size_t i = 0; i < series.rounds.size(); ++i) {
    writeIndent(output, level + 2);
    writeRoundEstimateStream(output, series.rounds[i], level + 2);
    if (i + 1 < series.rounds.size()) output << ',';
    output << '\n';
  }
  writeIndent(output, level + 1); output << "],\n";
  writeKey(output, "estimate_quantiles", level + 1);
  writeQuantileStream(output, series.estimate_quantiles, level + 1); output << '\n';
  writeIndent(output, level); output << '}';
}

void writeDriftEventStream(std::ostream& output, const DriftEvent& event, int level) {
  output << "{\n";
  writeKey(output, "drift_id", level + 1); writeJsonString(output, event.drift_id); output << ",\n";
  writeKey(output, "site_type", level + 1); writeJsonString(output, event.site_type); output << ",\n";
  writeKey(output, "first_round", level + 1); output << event.first_round << ",\n";
  writeKey(output, "last_round", level + 1); output << event.last_round << ",\n";
  writeKey(output, "direction", level + 1); writeJsonString(output, event.direction); output << ",\n";
  writeKey(output, "pre_rate", level + 1); writeJsonDouble(output, event.pre_rate); output << ",\n";
  writeKey(output, "post_rate", level + 1); writeJsonDouble(output, event.post_rate); output << ",\n";
  writeKey(output, "effect_pp", level + 1); writeJsonDouble(output, event.effect_pp); output << ",\n";
  writeKey(output, "likelihood_gain", level + 1); writeJsonDouble(output, event.likelihood_gain); output << ",\n";
  writeKey(output, "confidence", level + 1); writeJsonDouble(output, event.confidence); output << ",\n";
  writeKey(output, "responsible_slices", level + 1); output << '[';
  for (size_t i = 0; i < event.responsible_slices.size(); ++i) {
    if (i) output << ',';
    writeJsonString(output, event.responsible_slices[i]);
  }
  output << "],\n";
  writeKey(output, "contributions", level + 1); output << "[\n";
  for (size_t i = 0; i < event.contributions.size(); ++i) {
    writeIndent(output, level + 2);
    writeContributionStream(output, event.contributions[i], level + 2);
    if (i + 1 < event.contributions.size()) output << ',';
    output << '\n';
  }
  writeIndent(output, level + 1); output << "],\n";
  writeKey(output, "basis", level + 1); writeJsonString(output, event.basis); output << '\n';
  writeIndent(output, level); output << '}';
}

void writeRoundAccountStream(std::ostream& output, const RoundAccount& account, int level) {
  output << "{\n";
  writeKey(output, "round", level + 1); output << account.round << ",\n";
  writeKey(output, "site_type", level + 1); writeJsonString(output, account.site_type); output << ",\n";
  writeKey(output, "round_status", level + 1); writeJsonString(output, account.round_status); output << ",\n";
  writeKey(output, "drift_id", level + 1); writeJsonString(output, account.drift_id); output << ",\n";
  writeKey(output, "site_raw_ratio", level + 1); writeJsonDouble(output, account.site_raw_ratio); output << ",\n";
  writeKey(output, "site_corrected_ratio", level + 1); writeJsonDouble(output, account.site_corrected_ratio); output << ",\n";
  writeKey(output, "stability_coefficient", level + 1); writeJsonDouble(output, account.stability_coefficient); output << ",\n";
  writeKey(output, "slice_contributions", level + 1); output << "[\n";
  for (size_t i = 0; i < account.slices.size(); ++i) {
    writeIndent(output, level + 2);
    writeContributionStream(output, account.slices[i], level + 2);
    if (i + 1 < account.slices.size()) output << ',';
    output << '\n';
  }
  writeIndent(output, level + 1); output << "],\n";
  writeKey(output, "basis", level + 1); writeJsonString(output, account.basis); output << '\n';
  writeIndent(output, level); output << '}';
}

void writeDelayStream(std::ostream& output, const DelayAttribution& d, int level) {
  output << "{\n";
  writeKey(output, "slice_id", level + 1); writeJsonString(output, d.slice_id); output << ",\n";
  writeKey(output, "site_type", level + 1); writeJsonString(output, d.site_type); output << ",\n";
  writeKey(output, "time_band", level + 1); writeJsonString(output, d.time_band); output << ",\n";
  writeKey(output, "delay_ms", level + 1); output << d.delay_ms << ",\n";
  writeKey(output, "mechanism", level + 1); writeJsonString(output, d.mechanism); output << ",\n";
  writeKey(output, "affected_rounds", level + 1); output << '[';
  for (size_t i = 0; i < d.affected_rounds.size(); ++i) { if (i) output << ','; output << d.affected_rounds[i]; }
  output << "],\n";
  writeKey(output, "start_round", level + 1); output << d.start_round << ",\n";
  writeKey(output, "end_round", level + 1); output << d.end_round << ",\n";
  writeKey(output, "naive_early_rate", level + 1); writeJsonDouble(output, d.naive_early_rate); output << ",\n";
  writeKey(output, "corrected_rate", level + 1); writeJsonDouble(output, d.corrected_rate); output << ",\n";
  writeKey(output, "estimated_underestimation_pp", level + 1); writeJsonDouble(output, d.estimated_underestimation_pp); output << ",\n";
  writeKey(output, "correction_scale", level + 1); writeJsonDouble(output, d.correction_scale); output << ",\n";
  writeKey(output, "backfill_share", level + 1); writeJsonDouble(output, d.backfill_share); output << ",\n";
  writeKey(output, "confidence", level + 1); writeJsonDouble(output, d.confidence); output << ",\n";
  writeKey(output, "classification", level + 1); writeJsonString(output, d.classification); output << ",\n";
  writeKey(output, "evidence", level + 1); writeJsonString(output, d.evidence); output << '\n';
  writeIndent(output, level); output << '}';
}

void writeRepresentativeStream(std::ostream& output, const RepresentativenessAttribution& d, int level) {
  output << "{\n";
  writeKey(output, "slice_id", level + 1); writeJsonString(output, d.slice_id); output << ",\n";
  writeKey(output, "site_type", level + 1); writeJsonString(output, d.site_type); output << ",\n";
  writeKey(output, "time_band", level + 1); writeJsonString(output, d.time_band); output << ",\n";
  writeKey(output, "target_weight", level + 1); writeJsonDouble(output, d.target_weight); output << ",\n";
  writeKey(output, "observed_weight", level + 1); writeJsonDouble(output, d.observed_weight); output << ",\n";
  writeKey(output, "weight_gap", level + 1); writeJsonDouble(output, d.weight_gap); output << ",\n";
  writeKey(output, "weighted_rate", level + 1); writeJsonDouble(output, d.weighted_rate); output << ",\n";
  writeKey(output, "pooled_rate", level + 1); writeJsonDouble(output, d.pooled_rate); output << ",\n";
  writeKey(output, "composition_bias_pp", level + 1); writeJsonDouble(output, d.composition_bias_pp); output << ",\n";
  writeKey(output, "affected_rounds", level + 1); output << '[';
  for (size_t i = 0; i < d.affected_rounds.size(); ++i) { if (i) output << ','; output << d.affected_rounds[i]; }
  output << "],\n";
  writeKey(output, "start_round", level + 1); output << d.start_round << ",\n";
  writeKey(output, "end_round", level + 1); output << d.end_round << ",\n";
  writeKey(output, "mechanism", level + 1); writeJsonString(output, d.mechanism); output << ",\n";
  writeKey(output, "evidence", level + 1); writeJsonString(output, d.evidence); output << '\n';
  writeIndent(output, level); output << '}';
}

void writeRecollectStream(std::ostream& output, const RecollectItem& item, int level) {
  output << "{\n";
  writeKey(output, "site_type", level + 1); writeJsonString(output, item.site_type); output << ",\n";
  writeKey(output, "slices", level + 1); output << '[';
  for (size_t i = 0; i < item.slices.size(); ++i) { if (i) output << ','; writeJsonString(output, item.slices[i]); }
  output << "],\n";
  writeKey(output, "priority", level + 1); writeJsonString(output, item.priority); output << ",\n";
  writeKey(output, "rounds", level + 1); output << '[';
  for (size_t i = 0; i < item.rounds.size(); ++i) { if (i) output << ','; output << item.rounds[i]; }
  output << "],\n";
  writeKey(output, "reasons", level + 1); output << '[';
  for (size_t i = 0; i < item.reasons.size(); ++i) { if (i) output << ','; writeJsonString(output, item.reasons[i]); }
  output << "],\n";
  writeKey(output, "action", level + 1); writeJsonString(output, item.action); output << '\n';
  writeIndent(output, level); output << '}';
}

void writeResultStream(std::ostream& output, const DiagnosticResult& r) {
  output << "{\n";
  writeKey(output, "schema_version", 1); output << r.schema_version << ",\n";
  writeKey(output, "generated_by", 1); writeJsonString(output, r.generated_by); output << ",\n";
  writeKey(output, "input_digest", 1); writeJsonString(output, r.input_digest); output << ",\n";
  writeKey(output, "scheme_digest", 1); writeJsonString(output, r.scheme_digest); output << ",\n";
  writeKey(output, "rounds", 1); output << '[';
  for (size_t i = 0; i < r.rounds.size(); ++i) { if (i) output << ','; output << r.rounds[i]; }
  output << "],\n";
  writeKey(output, "site_types", 1); output << '[';
  for (size_t i = 0; i < r.site_types.size(); ++i) { if (i) output << ','; writeJsonString(output, r.site_types[i]); }
  output << "],\n";
  writeKey(output, "time_bands", 1); output << '[';
  for (size_t i = 0; i < r.time_bands.size(); ++i) { if (i) output << ','; writeJsonString(output, r.time_bands[i]); }
  output << "],\n";
  writeKey(output, "slice_ids", 1); output << '[';
  for (size_t i = 0; i < r.slice_ids.size(); ++i) { if (i) output << ','; writeJsonString(output, r.slice_ids[i]); }
  output << "],\n";
  writeKey(output, "schemes", 1); output << "[\n";
  for (size_t i = 0; i < r.schemes.size(); ++i) {
    const Scheme& s = r.schemes[i];
    writeIndent(output, 2); output << "{\n";
    writeKey(output, "scheme_id", 3); writeJsonString(output, s.id); output << ",\n";
    writeKey(output, "stratification", 3); writeJsonString(output, s.stratification); output << ",\n";
    writeKey(output, "round_order", 3); writeJsonString(output, s.round_order); output << ",\n";
    writeKey(output, "weight_mode", 3); writeJsonString(output, s.weight_mode); output << ",\n";
    writeKey(output, "description", 3); writeJsonString(output, s.description); output << '\n';
    writeIndent(output, 2); output << '}';
    if (i + 1 < r.schemes.size()) output << ',';
    output << '\n';
  }
  writeIndent(output, 1); output << "],\n";
  writeKey(output, "site_series", 1); output << "[\n";
  for (size_t i = 0; i < r.site_series.size(); ++i) { writeIndent(output, 2); writeSiteSeriesStream(output, r.site_series[i], 2); if (i+1<r.site_series.size()) output << ','; output << '\n'; }
  writeIndent(output, 1); output << "],\n";
  writeKey(output, "drift_events", 1); output << "[\n";
  for (size_t i = 0; i < r.drift_events.size(); ++i) { writeIndent(output, 2); writeDriftEventStream(output, r.drift_events[i], 2); if (i+1<r.drift_events.size()) output << ','; output << '\n'; }
  writeIndent(output, 1); output << "],\n";
  writeKey(output, "round_accounts", 1); output << "[\n";
  for (size_t i = 0; i < r.round_accounts.size(); ++i) { writeIndent(output, 2); writeRoundAccountStream(output, r.round_accounts[i], 2); if (i+1<r.round_accounts.size()) output << ','; output << '\n'; }
  writeIndent(output, 1); output << "],\n";
  writeKey(output, "delay_attributions", 1); output << "[\n";
  for (size_t i = 0; i < r.delay_attributions.size(); ++i) { writeIndent(output, 2); writeDelayStream(output, r.delay_attributions[i], 2); if (i+1<r.delay_attributions.size()) output << ','; output << '\n'; }
  writeIndent(output, 1); output << "],\n";
  writeKey(output, "representativeness_attributions", 1); output << "[\n";
  for (size_t i = 0; i < r.representativeness_attributions.size(); ++i) { writeIndent(output, 2); writeRepresentativeStream(output, r.representativeness_attributions[i], 2); if (i+1<r.representativeness_attributions.size()) output << ','; output << '\n'; }
  writeIndent(output, 1); output << "],\n";
  writeKey(output, "recollect_list", 1); output << "[\n";
  for (size_t i = 0; i < r.recollect_list.size(); ++i) { writeIndent(output, 2); writeRecollectStream(output, r.recollect_list[i], 2); if (i+1<r.recollect_list.size()) output << ','; output << '\n'; }
  writeIndent(output, 1); output << "],\n";
  writeKey(output, "acceptable_intervals", 1); output << "[\n";
  for (size_t i = 0; i < r.acceptable_intervals.size(); ++i) {
    const auto& interval = r.acceptable_intervals[i];
    writeIndent(output, 2); output << "{\n";
    writeKey(output, "site_type", 3); writeJsonString(output, interval.site_type); output << ",\n";
    writeKey(output, "start_round", 3); output << interval.start_round << ",\n";
    writeKey(output, "end_round", 3); output << interval.end_round << ",\n";
    writeKey(output, "round_count", 3); output << interval.round_count << ",\n";
    writeKey(output, "status", 3); writeJsonString(output, interval.status); output << '\n';
    writeIndent(output, 2); output << '}';
    if (i+1<r.acceptable_intervals.size()) output << ',';
    output << '\n';
  }
  writeIndent(output, 1); output << "],\n";
  writeKey(output, "edge_diagnosis", 1); output << "{\n";
  writeKey(output, "completed", 2); output << (r.edge.completed ? "true" : "false") << ",\n";
  writeKey(output, "round_count", 2); output << r.edge.round_count << ",\n";
  writeKey(output, "catalog_slice_count", 2); output << r.edge.catalog_slice_count << ",\n";
  writeKey(output, "observed_cell_count", 2); output << r.edge.observed_cell_count << ",\n";
  writeKey(output, "zero_season_sites", 2); output << r.edge.zero_season_sites << ",\n";
  writeKey(output, "zero_total_rounds", 2); output << r.edge.zero_total_rounds << ",\n";
  writeKey(output, "single_observation_slices", 2); output << r.edge.single_observation_slices << ",\n";
  writeKey(output, "notes", 2); output << '[';
  for (size_t i = 0; i < r.edge.notes.size(); ++i) { if (i) output << ','; writeJsonString(output, r.edge.notes[i]); }
  output << "]\n";
  writeIndent(output, 1); output << "},\n";
  writeKey(output, "runtime", 1); output << "{\n";
  writeKey(output, "wall_seconds", 2); writeJsonDouble(output, r.runtime.wall_seconds); output << ",\n";
  writeKey(output, "peak_rss_kb", 2); output << r.runtime.peak_rss_kb << ",\n";
  writeKey(output, "peak_rss_mib", 2); writeJsonDouble(output, static_cast<double>(r.runtime.peak_rss_kb) / 1024.0); output << ",\n";
  writeKey(output, "input_rows", 2); output << r.runtime.input_rows << ",\n";
  writeKey(output, "cell_count", 2); output << r.runtime.cell_count << ",\n";
  writeKey(output, "scheme_count", 2); output << r.runtime.scheme_count << '\n';
  writeIndent(output, 1); output << "},\n";
  writeKey(output, "warnings", 1); output << '[';
  for (size_t i = 0; i < r.warnings.size(); ++i) { if (i) output << ','; writeJsonString(output, r.warnings[i]); }
  output << "]\n";
  output << "}\n";
}

}  // namespace

int writeDiagnosticJson(const std::string& path, const DiagnosticResult& result) {
  std::ofstream output(path, std::ios::binary | std::ios::trunc);
  if (!output) return 2;
  writeResultStream(output, result);
  return static_cast<bool>(output) ? 0 : 3;
}

}  // namespace acoustic
