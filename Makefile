# Repeatable build for the GSB frame-stream query kernel delivery.
# Usage: make [CXX=/usr/bin/g++] [-jN] [all|test|clean]

CXX ?= g++
CXXSTD := -std=c++20
OPT ?= -O3
WARN := -Wall -Wextra -Wpedantic -Wshadow
CXXFLAGS += $(CXXSTD) $(OPT) -DNDEBUG $(WARN) -Iinclude -MMD -MP
LDFLAGS ?=
LDLIBS ?=

BUILD := build
OBJ := $(BUILD)/obj

CORE_SRCS := src/attribution.cpp src/framer.cpp src/fast_kernel.cpp src/baseline_kernel.cpp
CORE_OBJS := $(patsubst src/%.cpp,$(OBJ)/%.o,$(CORE_SRCS))
APP_OBJS := $(OBJ)/generator.o $(OBJ)/bench.o $(OBJ)/conformance.o

BINS := $(BUILD)/gsb-gen $(BUILD)/gsb-bench $(BUILD)/gsb-conformance

.PHONY: all test clean

all: $(BINS)

$(OBJ)/%.o: src/%.cpp
	@mkdir -p $(OBJ)
	$(CXX) $(CXXFLAGS) -c $< -o $@

$(BUILD)/gsb-gen: $(OBJ)/generator.o $(CORE_OBJS)
	$(CXX) $(CXXFLAGS) $^ $(LDFLAGS) $(LDLIBS) -o $@

$(BUILD)/gsb-bench: $(OBJ)/bench.o $(CORE_OBJS)
	$(CXX) $(CXXFLAGS) $^ $(LDFLAGS) $(LDLIBS) -o $@

$(BUILD)/gsb-conformance: $(OBJ)/conformance.o $(CORE_OBJS)
	$(CXX) $(CXXFLAGS) $^ $(LDFLAGS) $(LDLIBS) -o $@

test: $(BUILD)/gsb-conformance
	$(BUILD)/gsb-conformance unit

clean:
	rm -rf $(BUILD)

-include $(CORE_OBJS:.o=.d) $(APP_OBJS:.o=.d)
