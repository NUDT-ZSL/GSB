# Landscape candidate selection kernel.
# Only the C++17 standard library is required; no third-party packages.

ROOT_DIR := $(patsubst %/,%,$(dir $(abspath $(lastword $(MAKEFILE_LIST)))))
BUILD_DIR := $(ROOT_DIR)/build
OBJ_DIR := $(BUILD_DIR)/obj
BIN_DIR := $(ROOT_DIR)/bin
DEP_DIR := $(OBJ_DIR)/deps

CXX ?= g++

# Some WSL shells expose a user-level g++ wrapper whose sysroot is absent.
# Prefer the first compiler that can actually compile a trivial translation unit.
COMPILER_WORKS := $(shell $(CXX) -x c++ -E - </dev/null >/dev/null 2>&1 && echo yes)
ifeq ($(COMPILER_WORKS),)
  ifneq ($(wildcard /usr/bin/g++),)
    CXX := /usr/bin/g++
  endif
endif

CXXFLAGS ?= -std=c++17 -O3 -Wall -Wextra -Wpedantic
CXXFLAGS += -I$(ROOT_DIR)/include
LDFLAGS ?=
AR ?= ar
DEPFLAGS = -MMD -MP -MF $(DEP_DIR)/$(notdir $@).d

COMMON_SRCS := $(ROOT_DIR)/src/model_io.cpp
KERNEL_SRCS := $(ROOT_DIR)/src/candidate_kernel.cpp $(COMMON_SRCS)
GENERATOR_SRCS := $(ROOT_DIR)/src/generator.cpp $(COMMON_SRCS)
REFERENCE_SRCS := $(ROOT_DIR)/src/reference.cpp $(COMMON_SRCS)
VERIFIER_SRCS := $(ROOT_DIR)/src/verifier.cpp $(COMMON_SRCS)

OBJECTS := $(OBJ_DIR)/model_io.o \
           $(OBJ_DIR)/candidate_kernel.o \
           $(OBJ_DIR)/generator.o \
           $(OBJ_DIR)/reference.o \
           $(OBJ_DIR)/verifier.o \
           $(OBJ_DIR)/generate_main.o \
           $(OBJ_DIR)/reference_main.o \
           $(OBJ_DIR)/query_main.o \
           $(OBJ_DIR)/verify_main.o \
           $(OBJ_DIR)/bench_main.o \
           $(OBJ_DIR)/report_main.o \
           $(OBJ_DIR)/test_kernel.o \
           $(OBJ_DIR)/basic_usage.o

.PHONY: all test benchmark acceptance toolchain clean distclean

-include $(wildcard $(DEP_DIR)/*.d)

all: $(BIN_DIR)/landscape-generate \
     $(BIN_DIR)/landscape-reference \
     $(BIN_DIR)/landscape-query \
     $(BIN_DIR)/landscape-verify \
     $(BIN_DIR)/landscape-bench \
     $(BIN_DIR)/landscape-report \
     $(BIN_DIR)/test_kernel \
     $(BIN_DIR)/example-basic

toolchain:
	@echo "CXX=$(CXX)"
	$(CXX) --version | head -1
	$(AR) --version | head -1
	make --version | head -1

$(OBJ_DIR):
	mkdir -p $(OBJ_DIR) $(BIN_DIR) $(DEP_DIR)

$(OBJ_DIR)/%.o: $(ROOT_DIR)/src/%.cpp | $(OBJ_DIR)
	$(CXX) $(CXXFLAGS) $(DEPFLAGS) -c $< -o $@

$(OBJ_DIR)/test_kernel.o: $(ROOT_DIR)/tests/test_kernel.cpp | $(OBJ_DIR)
	mkdir -p $(DEP_DIR)
	$(CXX) $(CXXFLAGS) -MMD -MP -MF $(DEP_DIR)/test_kernel.d -c $< -o $@

$(OBJ_DIR)/basic_usage.o: $(ROOT_DIR)/examples/basic_usage.cpp | $(OBJ_DIR)
	mkdir -p $(DEP_DIR)
	$(CXX) $(CXXFLAGS) -MMD -MP -MF $(DEP_DIR)/basic_usage.d -c $< -o $@

$(BIN_DIR)/liblandscape_kernel.a: $(OBJ_DIR)/model_io.o $(OBJ_DIR)/candidate_kernel.o
	$(AR) rcs $@ $^

$(BIN_DIR)/landscape-generate: $(OBJ_DIR)/generate_main.o $(OBJ_DIR)/generator.o $(OBJ_DIR)/model_io.o
	$(CXX) $(CXXFLAGS) $^ $(LDFLAGS) -o $@

$(BIN_DIR)/landscape-reference: $(OBJ_DIR)/reference_main.o $(OBJ_DIR)/reference.o $(OBJ_DIR)/model_io.o
	$(CXX) $(CXXFLAGS) $^ $(LDFLAGS) -o $@

$(BIN_DIR)/landscape-query: $(OBJ_DIR)/query_main.o $(OBJ_DIR)/candidate_kernel.o $(OBJ_DIR)/model_io.o
	$(CXX) $(CXXFLAGS) $^ $(LDFLAGS) -o $@

$(BIN_DIR)/landscape-verify: $(OBJ_DIR)/verify_main.o $(OBJ_DIR)/verifier.o $(OBJ_DIR)/candidate_kernel.o $(OBJ_DIR)/model_io.o
	$(CXX) $(CXXFLAGS) $^ $(LDFLAGS) -o $@

$(BIN_DIR)/landscape-bench: $(OBJ_DIR)/bench_main.o $(OBJ_DIR)/candidate_kernel.o $(OBJ_DIR)/model_io.o
	$(CXX) $(CXXFLAGS) $^ $(LDFLAGS) -o $@

$(BIN_DIR)/landscape-report: $(OBJ_DIR)/report_main.o
	$(CXX) $(CXXFLAGS) $^ $(LDFLAGS) -o $@

$(BIN_DIR)/test_kernel: $(OBJ_DIR)/test_kernel.o $(OBJ_DIR)/generator.o $(OBJ_DIR)/reference.o $(OBJ_DIR)/candidate_kernel.o $(OBJ_DIR)/model_io.o
	$(CXX) $(CXXFLAGS) $^ $(LDFLAGS) -o $@

$(BIN_DIR)/example-basic: $(OBJ_DIR)/basic_usage.o $(BIN_DIR)/liblandscape_kernel.a
	$(CXX) $(CXXFLAGS) $< $(BIN_DIR)/liblandscape_kernel.a $(LDFLAGS) -o $@

test: all
	$(BIN_DIR)/test_kernel

benchmark acceptance: all
	bash $(ROOT_DIR)/scripts/run_acceptance.sh

clean:
	rm -rf $(BUILD_DIR) $(BIN_DIR)

distclean: clean
	rm -rf $(ROOT_DIR)/build/acceptance
