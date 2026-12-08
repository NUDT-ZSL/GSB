CXX := $(shell if [ -x /usr/bin/g++ ]; then echo /usr/bin/g++; else echo g++; fi)
CC := $(CXX)
BUILD_DIR := build
CXXFLAGS ?= -O3 -DNDEBUG -std=c++17 -Wall -Wextra -Wpedantic
LDFLAGS ?=
LDLIBS ?=

CORE_SRC := src/gb_core.cpp
GEN_SRC := src/gb_generate.cpp
CONVERT_SRC := src/gb_convert.cpp
VERIFY_SRC := src/gb_verify.cpp

CORE_OBJ := $(BUILD_DIR)/gb_core.o
GEN_OBJ := $(BUILD_DIR)/gb_generate.o
CONVERT_OBJ := $(BUILD_DIR)/gb_convert.o
VERIFY_OBJ := $(BUILD_DIR)/gb_verify.o

.PHONY: all clean test bench check-small

all: gb_generate gb_convert gb_verify

gb_generate: $(GEN_OBJ) $(CORE_OBJ)
	$(CXX) $(LDFLAGS) $^ $(LDLIBS) -o $@

gb_convert: $(CONVERT_OBJ) $(CORE_OBJ)
	$(CXX) $(LDFLAGS) $^ $(LDLIBS) -o $@

gb_verify: $(VERIFY_OBJ) $(CORE_OBJ)
	$(CXX) $(LDFLAGS) $^ $(LDLIBS) -o $@

$(BUILD_DIR)/%.o: src/%.cpp src/gb_core.hpp | $(BUILD_DIR)
	$(CXX) $(CXXFLAGS) -c $< -o $@

$(BUILD_DIR):
	mkdir -p $@

test: all
	./tests/run_acceptance.sh

check-small: all
	./tests/run_acceptance.sh

bench: all
	./tests/run_benchmark.sh

clean:
	rm -rf $(BUILD_DIR) gb_generate gb_convert gb_verify
