CXX ?= /usr/bin/g++
CMAKE ?= cmake
BUILD_DIR ?= build

.PHONY: all build example test selftest clean validate

all: build

build:
	$(CMAKE) -S . -B $(BUILD_DIR) -DCMAKE_BUILD_TYPE=Release -DCMAKE_CXX_COMPILER="$(CXX)"
	$(CMAKE) --build $(BUILD_DIR) --parallel $$(nproc)

selftest: build
	./$(BUILD_DIR)/gsb_tool selftest

test: build
	./$(BUILD_DIR)/gsb_tool selftest
	ctest --test-dir $(BUILD_DIR) --output-on-failure

example: build
	./$(BUILD_DIR)/gsb_example --out work/example

validate:
	./scripts/validate.sh

clean:
	rm -rf $(BUILD_DIR)
