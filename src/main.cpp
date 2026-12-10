#include "msmatch/core.hpp"

#include <cstdio>
#include <cstring>
#include <iostream>
#include <string>

namespace {

void printUsage() {
  std::cout <<
      "msmatch - mass-spectrometry peak-column matching kernel\n"
      "\n"
      "Usage:\n"
      "  msmatch analyze --dataset DIR --out DIR [--jobs N] [--only-round R]\n"
      "  msmatch match-file --peaks FILE --candidates FILE --config FILE --out FILE\n"
      "                    [--batch-id B] [--round R]\n"
      "  msmatch query --archive DIR-or-archive.jsonl --sample SAMPLE_ID --batch BATCH_ID\n"
      "  msmatch version\n";
}

std::string optionValue(int argc, char** argv, const std::string& name,
                        const std::string& fallback = "") {
  for (int i = 1; i < argc - 1; ++i) {
    if (name == argv[i]) return argv[i + 1];
  }
  return fallback;
}

bool hasOption(int argc, char** argv, const std::string& name) {
  for (int i = 1; i < argc; ++i) {
    if (name == argv[i]) return true;
  }
  return false;
}

int intOption(int argc, char** argv, const std::string& name, int fallback) {
  for (int i = 1; i < argc - 1; ++i) {
    if (name == argv[i]) {
      try {
        return std::stoi(argv[i + 1]);
      } catch (...) {
        return fallback;
      }
    }
  }
  return fallback;
}

}  // namespace

int main(int argc, char** argv) {
  if (argc < 2 || hasOption(argc, argv, "--help") || hasOption(argc, argv, "-h")) {
    printUsage();
    return argc < 2 ? 1 : 0;
  }
  const std::string command = argv[1];

  if (command == "version") {
    std::cout << "msmatch " << msmatch::kKernelVersion << "\n";
    return 0;
  }

  if (command == "analyze") {
    msmatch::RunOptions options;
    options.dataset_dir = optionValue(argc, argv, "--dataset");
    options.out_dir = optionValue(argc, argv, "--out");
    options.jobs = intOption(argc, argv, "--jobs", 0);
    options.only_round = intOption(argc, argv, "--only-round", -1);
    if (options.dataset_dir.empty() || options.out_dir.empty()) {
      std::fprintf(stderr, "analyze requires --dataset and --out\n");
      printUsage();
      return 2;
    }
    return msmatch::runAnalyze(options);
  }

  if (command == "match-file") {
    const std::string peaks = optionValue(argc, argv, "--peaks");
    const std::string candidates = optionValue(argc, argv, "--candidates");
    const std::string config = optionValue(argc, argv, "--config");
    const std::string out = optionValue(argc, argv, "--out");
    const std::string batch = optionValue(argc, argv, "--batch-id", "UNKNOWN");
    const int round = intOption(argc, argv, "--round", 0);
    if (peaks.empty() || candidates.empty() || config.empty() || out.empty()) {
      std::fprintf(stderr,
                   "match-file requires --peaks, --candidates, --config and --out\n");
      printUsage();
      return 2;
    }
    return msmatch::runMatchFile(peaks, candidates, config, out, batch, round);
  }

  if (command == "query") {
    const std::string archive = optionValue(argc, argv, "--archive");
    const std::string sample = optionValue(argc, argv, "--sample");
    const std::string batch = optionValue(argc, argv, "--batch");
    if (archive.empty() || sample.empty() || batch.empty()) {
      std::fprintf(stderr, "query requires --archive, --sample and --batch\n");
      printUsage();
      return 2;
    }
    return msmatch::runQuery(archive, sample, batch);
  }

  std::fprintf(stderr, "unknown command: %s\n", command.c_str());
  printUsage();
  return 2;
}
