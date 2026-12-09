ifeq ($(origin CXX), default)
CXX := /usr/bin/g++
endif

CXX ?= g++
CXXFLAGS ?= -std=c++17 -O3 -Wall -Wextra -Wpedantic -D_GNU_SOURCE

BUILD_DIR := build
KERNEL := $(BUILD_DIR)/tilecheck
BASELINE := $(BUILD_DIR)/tilecheck-baseline
KERNEL_ASAN := $(BUILD_DIR)/tilecheck-asan
BASELINE_ASAN := $(BUILD_DIR)/tilecheck-baseline-asan
MEASURE_RUNNER := $(BUILD_DIR)/measure-runner

.PHONY: all clean asan build

all: $(KERNEL) $(BASELINE) $(MEASURE_RUNNER)

$(BUILD_DIR):
	mkdir -p $(BUILD_DIR)

$(KERNEL): src/tilecheck.cpp include/tilecheck/contract.hpp include/tilecheck/crc32.hpp include/tilecheck/json.hpp | $(BUILD_DIR)
	$(CXX) $(CXXFLAGS) -Iinclude -pthread $< -o $@

$(BASELINE): src/baseline.cpp include/tilecheck/contract.hpp include/tilecheck/crc32.hpp include/tilecheck/json.hpp | $(BUILD_DIR)
	$(CXX) $(CXXFLAGS) -Iinclude -pthread $< -o $@

$(MEASURE_RUNNER): src/measure_runner.cpp | $(BUILD_DIR)
	$(CXX) $(CXXFLAGS) -pthread $< -o $@

$(KERNEL_ASAN): src/tilecheck.cpp include/tilecheck/contract.hpp include/tilecheck/crc32.hpp include/tilecheck/json.hpp | $(BUILD_DIR)
	$(CXX) -std=c++17 -O1 -g -Wall -Wextra -Wpedantic -D_GNU_SOURCE -fsanitize=address,undefined -fno-omit-frame-pointer -Iinclude -pthread $< -o $@

$(BASELINE_ASAN): src/baseline.cpp include/tilecheck/contract.hpp include/tilecheck/crc32.hpp include/tilecheck/json.hpp | $(BUILD_DIR)
	$(CXX) -std=c++17 -O1 -g -Wall -Wextra -Wpedantic -D_GNU_SOURCE -fsanitize=address,undefined -fno-omit-frame-pointer -Iinclude -pthread $< -o $@

asan: $(KERNEL_ASAN) $(BASELINE_ASAN)

clean:
	rm -rf $(BUILD_DIR)
