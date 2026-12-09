# 优先使用系统绝对路径编译器，避开某些环境 PATH 中失效的 gcc/cc 包装脚本；
# 若外部显式导出 CC（或 build.sh 传入 CC=...），则以外部值为准。
ifeq ($(origin CC),default)
CC := $(shell for candidate in /usr/bin/gcc /usr/bin/clang gcc clang cc; do \
  if "$$candidate" --version >/dev/null 2>&1; then echo "$$candidate"; break; fi; done)
endif
AR ?= ar
CFLAGS ?= -O3 -std=c11 -D_GNU_SOURCE -ffp-contract=off -Wall -Wextra -Wpedantic -Werror=implicit-function-declaration
LDLIBS ?= -lm

BUILD_DIR := build
INCLUDE_DIR := include
SRC_DIR := src

CORE_SOURCES := $(SRC_DIR)/json_min.c $(SRC_DIR)/sha256.c $(SRC_DIR)/ledger.c $(SRC_DIR)/kernel.c
CORE_OBJECTS := $(patsubst $(SRC_DIR)/%.c,$(BUILD_DIR)/%.o,$(CORE_SOURCES))
CLI_OBJECT := $(BUILD_DIR)/cli.o
CORE_LIBRARY := $(BUILD_DIR)/libglacier.a
CLI_BINARY := $(BUILD_DIR)/glacier

PYTHON ?= python3

.PHONY: all clean test benchmark acceptance verify

all: $(CLI_BINARY)

$(BUILD_DIR):
	mkdir -p $(BUILD_DIR)

$(BUILD_DIR)/%.o: $(SRC_DIR)/%.c $(INCLUDE_DIR)/glacier_reduce.h $(SRC_DIR)/json_min.h $(SRC_DIR)/sha256.h | $(BUILD_DIR)
	$(CC) $(CFLAGS) -I$(INCLUDE_DIR) -c $< -o $@

$(CORE_LIBRARY): $(CORE_OBJECTS)
	$(AR) rcs $@ $^

$(CLI_OBJECT): $(SRC_DIR)/cli.c $(INCLUDE_DIR)/glacier_reduce.h $(SRC_DIR)/json_min.h $(SRC_DIR)/sha256.h | $(BUILD_DIR)
	$(CC) $(CFLAGS) -I$(INCLUDE_DIR) -c $< -o $@

$(CLI_BINARY): $(CLI_OBJECT) $(CORE_LIBRARY)
	$(CC) $(CFLAGS) $< $(CORE_LIBRARY) $(LDLIBS) -o $@

test: all
	$(PYTHON) tests/test_contract.py

benchmark acceptance: all
	$(PYTHON) tools/acceptance.py

verify: all test
	$(PYTHON) tools/acceptance.py --quick

clean:
	rm -rf $(BUILD_DIR)
