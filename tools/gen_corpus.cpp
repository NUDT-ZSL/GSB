#include "birdsum/core.hpp"

#include <cstdlib>
#include <fstream>
#include <iostream>
#include <string>

namespace {

bool take(const std::vector<std::string>& args, std::size_t& i,
          std::string& v) {
  if (i + 1 >= args.size()) return false;
  v = args[++i];
  return true;
}

}  // namespace

int main(int argc, char** argv) {
  std::vector<std::string> args;
  for (int i = 1; i < argc; ++i) args.emplace_back(argv[i]);
  std::string out = "corpus.tsv";
  std::string sites = "sites.tsv";
  std::string truth = "truth.tsv";
  birdsum::GenOptions opt;
  bool write_sites = true;
  bool write_truth_file = true;
  for (std::size_t i = 0; i < args.size(); ++i) {
    const std::string& a = args[i];
    std::string v;
    if (a == "--out" || a == "-o") {
      if (!take(args, i, out)) return 2;
    } else if (a == "--sites") {
      if (!take(args, i, sites)) return 2;
    } else if (a == "--truth") {
      if (!take(args, i, truth)) return 2;
    } else if (a == "--sites-count") {
      if (!take(args, i, v)) return 2;
      opt.dense_sites = std::stoi(v);
    } else if (a == "--windows") {
      if (!take(args, i, v)) return 2;
      opt.windows_per_site = std::stoi(v);
    } else if (a == "--rounds") {
      if (!take(args, i, v)) return 2;
      opt.rounds = std::stoi(v);
    } else if (a == "--seed") {
      if (!take(args, i, v)) return 2;
      opt.seed = std::stoull(v);
    } else if (a == "--replicates") {
      if (!take(args, i, v)) return 2;
      opt.replicates = std::stoi(v);
    } else if (a == "--scale") {
      if (!take(args, i, v)) return 2;
      opt.dense_sites *= std::stoi(v);
      opt.windows_per_site *= std::stoi(v);
    } else if (a == "--coarse") {
      opt.coarse = true;
    } else if (a == "--no-specials") {
      opt.specials = false;
    } else if (a == "--no-sites-file") {
      write_sites = false;
    } else if (a == "--no-truth") {
      write_truth_file = false;
    } else if (a == "--help" || a == "-h") {
      std::cout
          << "gen_corpus --out corpus.tsv --sites sites.tsv --truth truth.tsv\n"
          << "  --sites-count N  --windows N  --rounds N  --seed S\n"
          << "  --replicates R   --coarse     --no-specials\n";
      return 0;
    } else {
      std::cerr << "unknown option " << a << "\n";
      return 2;
    }
  }
  birdsum::Generated gen = birdsum::generate_corpus(opt);
  std::string error;
  if (!birdsum::write_corpus(gen.corpus, out, error)) {
    std::cerr << error << "\n";
    return 1;
  }
  if (write_sites) {
    std::ofstream os(sites, std::ios::binary);
    if (!os) {
      std::cerr << "cannot write " << sites << "\n";
      return 1;
    }
    os << "site\n";
    for (const std::string& s : gen.corpus.roster) os << s << '\n';
  }
  if (write_truth_file && !birdsum::write_truth(gen.truth, truth, error)) {
    std::cerr << error << "\n";
    return 1;
  }
  std::cout << "wrote " << out << " rows=" << gen.corpus.rows.size()
            << " sites=" << gen.corpus.roster.size()
            << " truth_rows=" << gen.truth.size() << "\n";
  return 0;
}
