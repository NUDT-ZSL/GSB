#include "evidence.h"

#include <fstream>
#include <iomanip>
#include <sstream>
#include <stdexcept>

namespace rbd {

const std::vector<EvidenceEntry> EvidenceStore::kEmpty;

namespace {

std::string escape(const std::string& in) {
  std::string out;
  out.reserve(in.size());
  for (char c : in) {
    if (c == ' ' || c == '\\') {
      out.push_back('\\');
    }
    out.push_back(c);
  }
  return out;
}

std::string unescape(const std::string& in) {
  std::string out;
  out.reserve(in.size());
  for (std::size_t i = 0; i < in.size(); ++i) {
    if (in[i] == '\\' && i + 1 < in.size()) {
      out.push_back(in[++i]);
    } else {
      out.push_back(in[i]);
    }
  }
  return out;
}

}  // namespace

void EvidenceStore::appendRun(std::uint64_t run_id,
                              const DiagnosticReport& report) {
  for (const auto& band_kv : report.bands) {
    const BandReport& band = band_kv.second;
    for (const ExperimentResult& exp : band.experiments) {
      Key key{band.band_config, exp.experiment_id};
      auto it = data_.find(key);
      if (it == data_.end()) {
        it = data_.emplace(key, std::vector<EvidenceEntry>{}).first;
        keys_.push_back(key);
      }
      EvidenceEntry entry;
      entry.run_id = run_id;
      entry.band_config = band.band_config;
      entry.experiment_id = exp.experiment_id;
      entry.reason = reasonName(exp.reason);
      entry.ratio_estimate = exp.ratio_estimate;
      entry.drift = exp.drift;
      entry.drift_lo = exp.drift_lo;
      entry.drift_hi = exp.drift_hi;
      entry.out_of_bounds = exp.out_of_bounds;
      entry.verdict = verdictName(band.verdict);
      entry.basis = band.rationale;

      auto& vec = it->second;
      vec.push_back(std::move(entry));
      while (static_cast<int>(vec.size()) > max_per_experiment_) {
        vec.erase(vec.begin());  // evict oldest, keep newest
      }
    }
  }
}

void EvidenceStore::writeTo(const std::string& path) const {
  std::ofstream out(path);
  if (!out) {
    throw std::runtime_error("cannot write evidence file: " + path);
  }
  out << "# rbd-evidence-v1 max_per_experiment=" << max_per_experiment_
      << '\n';
  out << std::setprecision(17);
  for (const auto& key : keys_) {
    const auto& vec = data_.at(key);
    for (const auto& e : vec) {
      out << e.run_id << ' ' << escape(e.band_config) << ' '
          << escape(e.experiment_id) << ' ' << escape(e.reason) << ' '
          << e.ratio_estimate << ' ' << e.drift << ' ' << e.drift_lo << ' '
          << e.drift_hi << ' ' << (e.out_of_bounds ? 1 : 0) << ' '
          << escape(e.verdict) << ' ' << escape(e.basis) << '\n';
    }
  }
}

EvidenceStore EvidenceStore::readFrom(const std::string& path,
                                      int max_per_experiment) {
  std::ifstream in(path);
  if (!in) {
    throw std::runtime_error("cannot read evidence file: " + path);
  }
  EvidenceStore store(max_per_experiment);
  std::string line;
  std::size_t line_no = 0;
  while (std::getline(in, line)) {
    ++line_no;
    if (line.empty() || line[0] == '#') {
      continue;
    }
    std::istringstream iss(line);
    EvidenceEntry e;
    std::uint64_t run_id = 0;
    int oob_flag = 0;
    std::string band, exp, reason, verdict, basis;
    if (!(iss >> run_id >> band >> exp >> reason >> e.ratio_estimate >>
          e.drift >> e.drift_lo >> e.drift_hi >> oob_flag >> verdict)) {
      throw std::runtime_error("malformed evidence line " +
                               std::to_string(line_no));
    }
    std::getline(iss, basis);
    if (!basis.empty() && basis.front() == ' ') {
      basis.erase(0, 1);
    }
    e.run_id = run_id;
    e.band_config = unescape(band);
    e.experiment_id = unescape(exp);
    e.reason = unescape(reason);
    e.out_of_bounds = oob_flag != 0;
    e.verdict = unescape(verdict);
    e.basis = unescape(basis);

    Key key{e.band_config, e.experiment_id};
    auto it = store.data_.find(key);
    if (it == store.data_.end()) {
      it = store.data_.emplace(key, std::vector<EvidenceEntry>{}).first;
      store.keys_.push_back(key);
    }
    auto& vec = it->second;
    vec.push_back(std::move(e));
    while (static_cast<int>(vec.size()) > max_per_experiment) {
      vec.erase(vec.begin());
    }
  }
  return store;
}

const std::vector<EvidenceEntry>& EvidenceStore::entriesFor(
    const std::string& band, const std::string& experiment) const {
  auto it = data_.find({band, experiment});
  return it == data_.end() ? kEmpty : it->second;
}

std::size_t EvidenceStore::totalEntries() const {
  std::size_t n = 0;
  for (const auto& kv : data_) {
    n += kv.second.size();
  }
  return n;
}

}  // namespace rbd
