CXX ?= /usr/bin/g++
ifeq ($(CXX),g++)
CXX := /usr/bin/g++
endif
CPPFLAGS ?= -Isrc
CXXFLAGS ?= -std=c++20 -O3 -DNDEBUG -Wall -Wextra
LDFLAGS ?=

BUILD_DIR := build
OBJ_DIR := $(BUILD_DIR)/obj
CORE_SOURCES := src/kernel.cpp src/io.cpp src/sha256.cpp src/system.cpp src/report.cpp src/archive.cpp
CORE_OBJECTS := $(CORE_SOURCES:src/%.cpp=$(OBJ_DIR)/%.o)

.PHONY: all clean test bench lib

all: $(BUILD_DIR)/gskernel $(BUILD_DIR)/naive_checker $(BUILD_DIR)/generate

lib: $(BUILD_DIR)/libgskernel.a

$(BUILD_DIR)/libgskernel.a: $(CORE_OBJECTS)
	@mkdir -p $(BUILD_DIR)
	$(AR) rcs $@ $^

$(BUILD_DIR)/gskernel: $(CORE_OBJECTS) $(OBJ_DIR)/main.o
	$(CXX) $(CXXFLAGS) $(LDFLAGS) $^ -o $@

$(BUILD_DIR)/naive_checker: tools/naive_checker.cpp
	@mkdir -p $(BUILD_DIR)
	$(CXX) $(CXXFLAGS) $< -o $@

$(BUILD_DIR)/generate: tools/generate.cpp
	@mkdir -p $(BUILD_DIR)
	$(CXX) $(CXXFLAGS) $< -o $@

$(OBJ_DIR)/%.o: src/%.cpp
	@mkdir -p $(OBJ_DIR)
	$(CXX) $(CPPFLAGS) $(CXXFLAGS) -c $< -o $@

test: all
	bash scripts/run_tests.sh

bench: all
	bash scripts/run_benchmark.sh

clean:
	rm -rf $(BUILD_DIR)
