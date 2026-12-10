CXX ?= g++
CXXFLAGS ?= -O3 -std=c++17 -Wall -Wextra -Wpedantic -pthread
LDFLAGS ?=

TARGET := volcano-report
SOURCE := src/main.cpp

.PHONY: all clean test bench

all: $(TARGET)

$(TARGET): $(SOURCE)
	$(CXX) $(CXXFLAGS) $(SOURCE) -o $@ $(LDFLAGS)

test: $(TARGET)
	python3 tests/test_report.py --binary ./$(TARGET)

bench: $(TARGET)
	python3 tests/benchmark.py --binary ./$(TARGET)

clean:
	rm -f $(TARGET)
