CXX := /usr/bin/g++
CXXFLAGS ?= -std=c++20 -O3 -DNDEBUG -Wall -Wextra -Wpedantic -Iinclude
TESTFLAGS ?= -std=c++20 -O2 -Wall -Wextra -Wpedantic -Iinclude

.PHONY: all test clean

all: build/dfkctl build/test_kernel

build:
	mkdir -p build

build/dfkctl: src/main.cpp src/io.cpp src/distance_kernel.cpp src/stream_probe.cpp include/dfk/*.hpp | build
	$(CXX) $(CXXFLAGS) src/main.cpp src/io.cpp src/distance_kernel.cpp src/stream_probe.cpp -o $@

build/test_kernel: tests/test_kernel.cpp src/distance_kernel.cpp include/dfk/*.hpp | build
	$(CXX) $(TESTFLAGS) tests/test_kernel.cpp src/distance_kernel.cpp -o $@

test: build/test_kernel
	./build/test_kernel

clean:
	rm -rf build
