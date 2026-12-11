BUILD ?= build
CMAKE ?= cmake
CXX_BIN := $(shell if [ -x /usr/bin/g++ ]; then echo /usr/bin/g++; else command -v g++; fi)
CC_BIN := $(shell if [ -x /usr/bin/gcc ]; then echo /usr/bin/gcc; else command -v gcc; fi)

.PHONY: all clean test data verify bench

all:
	@mkdir -p $(BUILD)
	@cd $(BUILD) && $(CMAKE) .. -DCMAKE_BUILD_TYPE=Release -DCMAKE_CXX_COMPILER=$(CXX_BIN) -DCMAKE_C_COMPILER=$(CC_BIN) >/dev/null && $(MAKE) --no-print-directory -j$$(nproc)

test: all
	@cd $(BUILD) && ctest --output-on-failure

data: all
	@mkdir -p $(BUILD)/data
	@$(BUILD)/gen_corpus --out $(BUILD)/data/corpus_base.tsv --sites $(BUILD)/data/sites_base.tsv --truth $(BUILD)/data/truth_base.tsv --sites-count 180 --windows 120 --seed 20261211
	@$(BUILD)/gen_corpus --out $(BUILD)/data/corpus_3x.tsv --sites $(BUILD)/data/sites_3x.tsv --truth $(BUILD)/data/truth_3x.tsv --sites-count 540 --windows 360 --seed 20261211
	@$(BUILD)/gen_corpus --out $(BUILD)/data/corpus_replicates.tsv --sites $(BUILD)/data/sites_replicates.tsv --truth $(BUILD)/data/truth_replicates.tsv --sites-count 60 --windows 120 --seed 777 --replicates 24
	@$(BUILD)/gen_corpus --out $(BUILD)/data/corpus_pair_fine.tsv --sites $(BUILD)/data/sites_pair.tsv --truth $(BUILD)/data/truth_pair.tsv --sites-count 60 --windows 120 --seed 424242 --no-specials
	@$(BUILD)/gen_corpus --out $(BUILD)/data/corpus_pair_coarse.tsv --sites $(BUILD)/data/sites_pair.tsv --truth $(BUILD)/data/truth_pair.tsv --sites-count 60 --windows 120 --seed 424242 --no-specials --coarse

verify: all
	@./scripts/verify.sh

bench: all
	@./scripts/bench.sh

clean:
	@rm -rf $(BUILD)
