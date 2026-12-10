CXX ?= g++
ifeq ($(CXX),g++)
CXX := /usr/bin/g++
endif

CXXFLAGS ?= -std=c++17 -O3 -DNDEBUG -Wall -Wextra -D_GLIBCXX_ASSERTIONS
CPPFLAGS ?= -Iinclude -MMD -MP
LDFLAGS ?=

BUILD := build
OBJ := $(BUILD)/obj

CORE_SOURCES := src/kernel.cpp src/system.cpp src/report.cpp
CORE_OBJECTS := $(CORE_SOURCES:src/%.cpp=$(OBJ)/%.o)
DEPS := $(CORE_OBJECTS:.o=.d) $(OBJ)/main.d $(OBJ)/bench.d $(OBJ)/test_kernel.d

.PHONY: all clean test acceptance corpus

all: $(BUILD)/glaze_group $(BUILD)/glaze_bench $(BUILD)/glaze_tests

$(BUILD)/glaze_group: $(OBJ)/main.o $(CORE_OBJECTS)
	@mkdir -p $(BUILD)
	$(CXX) $(CXXFLAGS) $(LDFLAGS) $^ -o $@

$(BUILD)/glaze_bench: $(OBJ)/bench.o $(OBJ)/kernel.o $(OBJ)/system.o
	@mkdir -p $(BUILD)
	$(CXX) $(CXXFLAGS) $(LDFLAGS) $^ -o $@

$(BUILD)/glaze_tests: $(OBJ)/test_kernel.o $(CORE_OBJECTS)
	@mkdir -p $(BUILD)
	$(CXX) $(CXXFLAGS) $(LDFLAGS) $^ -o $@

$(OBJ)/%.o: src/%.cpp
	@mkdir -p $(@D)
	$(CXX) $(CPPFLAGS) $(CXXFLAGS) -c $< -o $@

$(OBJ)/test_kernel.o: tests/test_kernel.cpp
	@mkdir -p $(@D)
	$(CXX) $(CPPFLAGS) $(CXXFLAGS) -c $< -o $@

test: $(BUILD)/glaze_tests
	./$(BUILD)/glaze_tests

corpus:
	python3 tools/generate_corpus.py --profile main --out-dir corpus/main
	python3 tools/generate_corpus.py --profile order --out-dir corpus/order
	python3 tools/generate_corpus.py --profile memory --batches 1000 --families 100 \
	  --out-dir corpus/memory_base --seed 2026121001
	python3 tools/generate_corpus.py --profile memory --batches 4000 --families 100 \
	  --out-dir corpus/memory_4x --seed 2026121002

acceptance: all test
	python3 tools/acceptance.py

clean:
	rm -rf $(BUILD)

-include $(DEPS)
