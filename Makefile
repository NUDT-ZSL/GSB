# GSB channel attribution engine — C++17 (built with system g++).

# The user PATH may contain a stale g++ wrapper whose toolchain home is gone;
# probe and fall back to the system compiler. Command-line CXX=... overrides.
PROBE_CXX := $(shell if g++ --version >/dev/null 2>&1; then echo g++; elif [ -x /usr/bin/g++ ]; then echo /usr/bin/g++; else echo g++; fi)
ifeq ($(origin CXX),default)
CXX := $(PROBE_CXX)
endif
CXXFLAGS ?= -std=c++17 -O3 -Wall -Wextra -Wno-unused-parameter -pthread
LDFLAGS ?= -pthread

BUILD := build
BIN := $(BUILD)/gsb-channel
TESTBIN := $(BUILD)/test_geometry

CORE_SRCS := src/channel.cpp

.PHONY: all clean test selftest

all: $(BIN)

$(BUILD):
	mkdir -p $(BUILD)

$(BIN): src/main.cpp $(CORE_SRCS) src/channel.hpp src/json.hpp | $(BUILD)
	$(CXX) $(CXXFLAGS) -o $@ src/main.cpp $(CORE_SRCS) $(LDFLAGS)

$(TESTBIN): tests/test_geometry.cpp $(CORE_SRCS) src/channel.hpp src/json.hpp | $(BUILD)
	$(CXX) $(CXXFLAGS) -I src -o $@ tests/test_geometry.cpp $(CORE_SRCS) $(LDFLAGS)

test: $(TESTBIN)
	$(TESTBIN)

selftest: $(BIN)
	$(BIN) selftest

clean:
	rm -rf $(BUILD)
