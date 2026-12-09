CC ?= cc
AR ?= ar
CFLAGS ?= -O3 -std=c11 -D_GNU_SOURCE -Wall -Wextra -Wpedantic
LDFLAGS ?=

BUILD_DIR := build
INCLUDE_DIR := include
SRC_DIR := src

CORE_SOURCES := $(SRC_DIR)/json.c $(SRC_DIR)/parse.c $(SRC_DIR)/kernel.c $(SRC_DIR)/ledger.c
CORE_OBJECTS := $(patsubst $(SRC_DIR)/%.c,$(BUILD_DIR)/%.o,$(CORE_SOURCES))
CLI_OBJECT := $(BUILD_DIR)/cli.o
BENCH_OBJECT := $(BUILD_DIR)/bench.o
CORE_LIBRARY := $(BUILD_DIR)/libttsubtitle.a
CLI_BINARY := $(BUILD_DIR)/ttsubtitle
BENCH_BINARY := $(BUILD_DIR)/tt_bench

.PHONY: all clean test

all: $(CLI_BINARY) $(BENCH_BINARY)

$(BUILD_DIR):
	mkdir -p $(BUILD_DIR)

$(BUILD_DIR)/%.o: $(SRC_DIR)/%.c $(INCLUDE_DIR)/tt_subtitle.h $(SRC_DIR)/json.h $(SRC_DIR)/tt_internal.h | $(BUILD_DIR)
	$(CC) $(CFLAGS) -I$(INCLUDE_DIR) -c $< -o $@

$(CORE_LIBRARY): $(CORE_OBJECTS)
	$(AR) rcs $@ $^

$(CLI_BINARY): $(CLI_OBJECT) $(CORE_LIBRARY)
	$(CC) $(CFLAGS) $< $(CORE_LIBRARY) $(LDFLAGS) -o $@

$(BENCH_BINARY): $(BENCH_OBJECT) $(CORE_LIBRARY)
	$(CC) $(CFLAGS) $< $(CORE_LIBRARY) $(LDFLAGS) -o $@

test: all
	python3 tests/test_contract.py

clean:
	rm -rf $(BUILD_DIR)
