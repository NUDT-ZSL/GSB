#pragma once

#include "pollinator/types.hpp"

#include <string>

namespace pollinator {

struct GeneratorOptions {
  int seed = 20261211;
  int scale = 1;
};

struct GeneratedCorpus {
  Ledger ledger;
  int scale = 1;
  int close_pair_first_group = 0;
  int close_pair_second_group = 0;
  int singleton_group = 0;
  int zero_count_group = 0;
  int single_plot_group = 0;
  std::vector<int> interrupted_periods;
};

GeneratedCorpus generate_corpus(const GeneratorOptions& options);
std::string generate_corpus_json(const GeneratedCorpus& corpus, const GeneratorOptions& options);

}  // namespace pollinator
