CXX := /usr/bin/g++
CXXFLAGS ?= -std=c++17 -O3 -Wall -Wextra -Wpedantic -I src

.PHONY: all build test selftest fuzz acceptance clean

all: build

build: build/court-stream build/court-bench

build/court-stream: src/court_processor.cpp src/court_parser.h
	mkdir -p build
	$(CXX) $(CXXFLAGS) src/court_processor.cpp -o $@

build/court-bench: src/court_bench.cpp src/court_parser.h
	mkdir -p build
	$(CXX) $(CXXFLAGS) src/court_bench.cpp -o $@

selftest: build/court-stream
	./build/court-stream selftest

build/test_fuzz_cuts: tests/test_fuzz_cuts.cpp src/court_parser.h
	mkdir -p build
	$(CXX) $(CXXFLAGS) $< -o $@

fuzz: build/test_fuzz_cuts
	./build/test_fuzz_cuts

test: selftest fuzz

acceptance: build
	python3 tools/run_acceptance.py

clean:
	rm -f build/court-stream build/court-bench
