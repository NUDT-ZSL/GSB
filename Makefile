# The evaluation image currently injects a CXX wrapper from the environment;
# an explicit default keeps `make` reproducible on standard Ubuntu toolchains.
CXX := /usr/bin/g++
CXXFLAGS ?= -O3 -DNDEBUG -std=c++17 -Wall -Wextra -Wconversion -Wshadow
LDFLAGS ?=

TARGET := gsb
SOURCES := src/gsb.cpp

.PHONY: all clean test bench quickbench

all: $(TARGET)

$(TARGET): $(SOURCES)
	$(CXX) $(CXXFLAGS) -o $@ $(SOURCES) $(LDFLAGS)

test: $(TARGET)
	python3 tests/test_gsb.py ./$(TARGET)

quickbench: $(TARGET)
	python3 tests/bench_gsb.py --binary ./$(TARGET) --workdir build/bench-quick \
		--blocks 24000 --target-mib 96 --min-channels 10000000

bench: $(TARGET)
	python3 tests/bench_gsb.py --binary ./$(TARGET) --workdir build/bench \
		--blocks 24000 --target-mib 96 --min-channels 10000000 --scale

clean:
	rm -f $(TARGET)
	rm -rf build
