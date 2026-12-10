.PHONY: all build test clean full-test

BUILD_DIR ?= build
CMAKE ?= cmake

ifeq ($(origin CXX),default)
CXX := /usr/bin/g++-15
endif

all: build

build:
	$(CMAKE) -S . -B $(BUILD_DIR) -DCMAKE_BUILD_TYPE=Release \
		-DCMAKE_CXX_COMPILER=$(CXX)
	$(CMAKE) --build $(BUILD_DIR) -j

test: build
	ctest --test-dir $(BUILD_DIR) --output-on-failure
	./$(BUILD_DIR)/aerowx-tests

full-test: build
	./$(BUILD_DIR)/aerowx-tests --full

clean:
	rm -rf $(BUILD_DIR)
