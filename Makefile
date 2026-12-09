ifeq ($(origin CXX),default)
CXX := $(shell for candidate in /usr/bin/g++ /usr/bin/c++ g++ c++; do \
  if "$$candidate" --version >/dev/null 2>&1; then echo "$$candidate"; break; fi; done)
endif
AR ?= ar
PYTHON ?= python3

CXXFLAGS ?= -O3 -std=c++17 -DNDEBUG -Wall -Wextra -Wpedantic
CPPFLAGS ?= -Iinclude -Isrc
BUILD_DIR := build
CORE_OBJECTS := $(BUILD_DIR)/kernel.o
CLI_OBJECT := $(BUILD_DIR)/cli.o
CORE_LIBRARY := $(BUILD_DIR)/libwasteassign.a
BINARY := $(BUILD_DIR)/wasteassign
API_SMOKE := $(BUILD_DIR)/api_smoke

.PHONY: all clean test acceptance verify

all: $(BINARY)

$(BUILD_DIR):
	mkdir -p $(BUILD_DIR)

$(BUILD_DIR)/kernel.o: src/kernel.cpp include/waste_assign.h src/json.hpp | $(BUILD_DIR)
	$(CXX) $(CPPFLAGS) $(CXXFLAGS) -c $< -o $@

$(BUILD_DIR)/cli.o: src/cli.cpp include/waste_assign.h src/json.hpp | $(BUILD_DIR)
	$(CXX) $(CPPFLAGS) $(CXXFLAGS) -c $< -o $@

$(CORE_LIBRARY): $(CORE_OBJECTS)
	$(AR) rcs $@ $^

$(BINARY): $(CLI_OBJECT) $(CORE_LIBRARY)
	$(CXX) $(CXXFLAGS) $< $(CORE_LIBRARY) -o $@

$(API_SMOKE): tests/api_smoke.cpp include/waste_assign.h $(CORE_LIBRARY) | $(BUILD_DIR)
	$(CXX) $(CPPFLAGS) $(CXXFLAGS) $< $(CORE_LIBRARY) -o $@

test: all $(API_SMOKE)
	$(API_SMOKE)
	$(PYTHON) tests/test_contract.py

acceptance: all
	$(PYTHON) tools/acceptance.py

verify: all test acceptance

clean:
	rm -rf $(BUILD_DIR)
