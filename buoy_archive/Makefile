# 浮标遥测归档任务：纯 C++17 标准库构建三个程序
#   buoy-gen     固定种子归档/真值生成器
#   buoy-kernel  流式处理内核（process / aggregate）
#   buoy-measure 对照测量与验收程序（verify / split / bench / all）

# 允许命令行/环境覆盖；默认检测 PATH 中 g++ 是否真的可编译
CXX      ?= g++
CXXFLAGS ?= -std=c++17 -O2 -Wall -Wextra -Wno-unused-parameter -Isrc -D_GNU_SOURCE
LDFLAGS  ?=

ifeq ($(origin CXX),default)
  GXX_CHECK := $(shell printf 'int main(){return 0;}' | $(CXX) -std=c++17 -x c++ - -o /tmp/ba_make_gxx_check 2>/dev/null && echo OK || echo BAD)
  ifneq ($(GXX_CHECK),OK)
    CXX := /usr/bin/g++
  endif
endif

BUILD_DIR := build
SRC_DIR   := src
CORE_SRCS := $(SRC_DIR)/core/format.cpp $(SRC_DIR)/core/codec.cpp $(SRC_DIR)/core/trust.cpp
CORE_OBJS := $(CORE_SRCS:$(SRC_DIR)/%.cpp=$(BUILD_DIR)/%.o)

GEN_BIN     := $(BUILD_DIR)/buoy-gen
KERNEL_BIN  := $(BUILD_DIR)/buoy-kernel
MEASURE_BIN := $(BUILD_DIR)/buoy-measure

.PHONY: all toolchain build clean run

all: $(GEN_BIN) $(KERNEL_BIN) $(MEASURE_BIN)

toolchain:
	bash scripts/prepare_toolchain.sh

$(BUILD_DIR)/core/%.o: $(SRC_DIR)/core/%.cpp
	@mkdir -p $(dir $@)
	$(CXX) $(CXXFLAGS) -c $< -o $@

$(GEN_BIN): $(SRC_DIR)/gen/generator.cpp $(CORE_OBJS)
	@mkdir -p $(BUILD_DIR)
	$(CXX) $(CXXFLAGS) $< $(CORE_OBJS) -o $@ $(LDFLAGS)

$(KERNEL_BIN): $(SRC_DIR)/kernel/kernel.cpp $(CORE_OBJS)
	@mkdir -p $(BUILD_DIR)
	$(CXX) $(CXXFLAGS) $< $(CORE_OBJS) -o $@ $(LDFLAGS)

$(MEASURE_BIN): $(SRC_DIR)/measure/measure.cpp $(CORE_OBJS)
	@mkdir -p $(BUILD_DIR)
	$(CXX) $(CXXFLAGS) $< $(CORE_OBJS) -o $@ $(LDFLAGS)

TEST_BIN := $(BUILD_DIR)/test_codec

$(TEST_BIN): tests/test_codec.cpp $(CORE_OBJS)
	@mkdir -p $(BUILD_DIR)
	$(CXX) $(CXXFLAGS) $< $(CORE_OBJS) -o $@ $(LDFLAGS)

test: $(TEST_BIN)
	./$(TEST_BIN)

build: all

clean:
	rm -rf $(BUILD_DIR)
