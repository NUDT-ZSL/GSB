#include "birdsum/core.hpp"

#include <algorithm>
#include <chrono>
#include <cstdlib>
#include <iostream>
#include <string>
#include <vector>

namespace {

void usage() {
  std::cout
      << "birdsum - bird banding recapture effort summarizer\n\n"
      << "Usage:\n"
      << "  birdsum analyze --input CORPUS.tsv [options]\n"
      << "  birdsum query --out OUTDIR --site SITE [--round R] [--format json|tsv]\n"
      << "  birdsum version\n\n"
      << "Analysis options:\n"
      << "  --definitions FILE      separate per-window declaration table\n"
      << "  --sites FILE            site roster (needed to report empty sites)\n"
      << "  --out DIR               output directory (default birdsum_out)\n"
      << "  --effort-scale N        positional net-hour quantization (default 1000)\n"
      << "  --min-duration MIN      short-window threshold (default 5)\n"
      << "  --dispersion auto|poisson\n"
      << "  --max-phi N             overdispersion cap (default 2.0)\n"
      << "  --max-width-ratio N     CI width cap vs Poisson support (default 1.5)\n"
      << "  --change-min-seg N      minimum windows on each side of a change\n"
      << "\n"
      << "Output files: site_summary.tsv, site_round_summary.tsv,\n"
      << "site_segment_summary.tsv, change_points.tsv, window_disposition.tsv,\n"
      << "include_sites.tsv, include_windows.tsv, resample_list.tsv, summary.json\n";
}

bool arg_value(const std::vector<std::string>& args, std::size_t& i,
               std::string& out) {
  if (i + 1 >= args.size()) return false;
  out = args[++i];
  return true;
}

int cmd_analyze(const std::vector<std::string>& args) {
  std::string input;
  std::string definitions;
  std::string roster;
  std::string outdir = "birdsum_out";
  bool no_write = false;
  birdsum::Config cfg;
  for (std::size_t i = 0; i < args.size(); ++i) {
    const std::string& a = args[i];
    std::string v;
    if (a == "--input" || a == "-i") {
      if (!arg_value(args, i, input)) {
        std::cerr << "missing --input value\n";
        return 2;
      }
    } else if (a == "--definitions" || a == "--windows") {
      if (!arg_value(args, i, definitions)) return 2;
    } else if (a == "--sites") {
      if (!arg_value(args, i, roster)) return 2;
    } else if (a == "--out" || a == "-o") {
      if (!arg_value(args, i, outdir)) return 2;
    } else if (a == "--effort-scale") {
      if (!arg_value(args, i, v)) return 2;
      cfg.effort_scale = std::stod(v);
      cfg.effort_scale_explicit = true;
    } else if (a == "--min-duration") {
      if (!arg_value(args, i, v)) return 2;
      cfg.min_duration_min = std::stod(v);
    } else if (a == "--dispersion") {
      if (!arg_value(args, i, v)) return 2;
      cfg.dispersion =
          v == "poisson" ? birdsum::DispersionMode::Poisson
                         : birdsum::DispersionMode::Auto;
    } else if (a == "--max-phi") {
      if (!arg_value(args, i, v)) return 2;
      cfg.max_phi = std::stod(v);
    } else if (a == "--max-width-ratio") {
      if (!arg_value(args, i, v)) return 2;
      cfg.max_width_ratio = std::stod(v);
    } else if (a == "--change-min-seg") {
      if (!arg_value(args, i, v)) return 2;
      cfg.change_min_seg = std::stoi(v);
    } else if (a == "--rebin-minutes") {
      if (!arg_value(args, i, v)) return 2;
      cfg.rebin_minutes = std::stoi(v);
    } else if (a == "--no-write") {
      no_write = true;
    } else if (a == "--help" || a == "-h") {
      usage();
      return 0;
    } else {
      std::cerr << "unknown option: " << a << "\n";
      return 2;
    }
  }
  if (input.empty()) {
    std::cerr << "--input is required\n";
    return 2;
  }

  birdsum::Corpus corpus;
  std::string error;
  const auto t0 = std::chrono::steady_clock::now();
  if (!birdsum::parse_corpus(input, cfg, corpus, error)) {
    std::cerr << error << "\n";
    return 1;
  }
  if (!roster.empty()) {
    std::vector<std::string> sites;
    if (!birdsum::parse_roster(roster, sites, error)) {
      std::cerr << error << "\n";
      return 1;
    }
    corpus.roster.insert(corpus.roster.end(), sites.begin(), sites.end());
  }
  if (!definitions.empty()) {
    std::vector<birdsum::RawRow> defs;
    if (!birdsum::parse_definitions(definitions, cfg, defs, error)) {
      std::cerr << error << "\n";
      return 1;
    }
    for (birdsum::RawRow& r : defs) {
      corpus.roster.push_back(r.site);
      corpus.rows.push_back(std::move(r));
    }
  }
  std::sort(corpus.roster.begin(), corpus.roster.end());
  corpus.roster.erase(std::unique(corpus.roster.begin(), corpus.roster.end()),
                      corpus.roster.end());

  const auto t1 = std::chrono::steady_clock::now();
  birdsum::AnalysisResult result = birdsum::analyze(corpus);
  const auto t2 = std::chrono::steady_clock::now();
  if (!no_write && !birdsum::write_outputs(result, outdir, error)) {
    std::cerr << error << "\n";
    return 1;
  }
  const auto t3 = std::chrono::steady_clock::now();
  if (std::getenv("BIRDSUM_TIMING")) {
    auto ms = [](auto a, auto b) {
      return std::chrono::duration<double, std::milli>(b - a).count();
    };
    std::cerr << "timing_ms parse=" << ms(t0, t1) << " analyze="
              << ms(t1, t2) << " write=" << ms(t2, t3) << "\n";
  }
  long long included = 0;
  for (const auto& s : result.sites) {
    if (s.included) ++included;
  }
  std::cout << "rows=" << result.n_rows << " unique_windows="
            << result.n_unique_windows << " sites=" << result.sites.size()
            << " included_sites=" << included
            << " change_points=" << result.all_changes.size()
            << " out=" << outdir << "\n";
  return 0;
}

int cmd_query(const std::vector<std::string>& args) {
  std::string outdir;
  std::string site;
  std::string round_text;
  std::string format = "json";
  for (std::size_t i = 0; i < args.size(); ++i) {
    const std::string& a = args[i];
    std::string v;
    if (a == "--out" || a == "-o") {
      if (!arg_value(args, i, outdir)) return 2;
    } else if (a == "--site" || a == "-s") {
      if (!arg_value(args, i, site)) return 2;
    } else if (a == "--round" || a == "-r") {
      if (!arg_value(args, i, round_text)) return 2;
    } else if (a == "--format") {
      if (!arg_value(args, i, format)) return 2;
    } else if (a == "--help" || a == "-h") {
      usage();
      return 0;
    } else {
      std::cerr << "unknown option: " << a << "\n";
      return 2;
    }
  }
  if (outdir.empty() || site.empty()) {
    std::cerr << "--out and --site are required\n";
    return 2;
  }
  std::string out, error;
  if (!birdsum::query_site(outdir, site, round_text, format != "tsv", out,
                           error)) {
    std::cerr << error << "\n";
    return 1;
  }
  std::cout << out;
  return 0;
}

}  // namespace

int main(int argc, char** argv) {
  std::vector<std::string> args;
  for (int i = 1; i < argc; ++i) args.emplace_back(argv[i]);
  if (args.empty()) {
    usage();
    return 0;
  }
  const std::string cmd = args.front();
  args.erase(args.begin());
  if (cmd == "analyze" || cmd == "summarize" || cmd == "run") {
    return cmd_analyze(args);
  }
  if (cmd == "query") return cmd_query(args);
  if (cmd == "version" || cmd == "--version") {
    std::cout << "birdsum 1.0\n";
    return 0;
  }
  if (cmd == "--help" || cmd == "-h" || cmd == "help") {
    usage();
    return 0;
  }
  // Convenience: birdsum --input file --out dir
  args.insert(args.begin(), cmd);
  return cmd_analyze(args);
}
