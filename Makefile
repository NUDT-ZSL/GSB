# 交付内核(-O3 -march=native)与参考实现(-O2)分开编译。
# 用法: make            -> 构建 build/ 下全部产物
#        make acceptance -> 构建并运行完整验收脚本

# ~/.local/bin/g++ 包装脚本在本环境失效, 默认使用系统编译器; 可用 make CXX=... 覆盖。
CXX := /usr/bin/g++
BASEFLAGS := -std=c++17 -Wall -Wextra -Isrc
KERNFLAGS := $(BASEFLAGS) -O3 -march=native
REFFLAGS  := $(BASEFLAGS) -O2
GENFLAGS  := $(BASEFLAGS) -O2

BUILD := build

.PHONY: all clean acceptance

all: $(BUILD)/libspdsolve.so $(BUILD)/genbatch $(BUILD)/runner $(BUILD)/verify $(BUILD)/c_client

$(BUILD):
	mkdir -p $(BUILD)

$(BUILD)/libspdsolve.so: src/kernel.cpp src/kernel.h src/common.h src/kernel_avx.h | $(BUILD)
	$(CXX) $(KERNFLAGS) -fPIC -shared -o $@ src/kernel.cpp

$(BUILD)/kernel_static.o: src/kernel.cpp src/kernel.h src/common.h src/kernel_avx.h | $(BUILD)
	$(CXX) $(KERNFLAGS) -c -o $@ src/kernel.cpp

$(BUILD)/reference.o: src/reference.cpp src/reference.h src/common.h | $(BUILD)
	$(CXX) $(REFFLAGS) -c -o $@ src/reference.cpp

$(BUILD)/genbatch: src/generator.cpp src/common.h | $(BUILD)
	$(CXX) $(GENFLAGS) -o $@ src/generator.cpp

# runner 静态链接交付内核(与共享库同一份源码), 参考实现静态编入用于基线对比。
# 共享库 libspdsolve.so 同时交付, 供外部进程动态链接高频调用。
$(BUILD)/runner: src/runner.cpp src/common.h src/kernel.h $(BUILD)/kernel_static.o $(BUILD)/reference.o | $(BUILD)
	$(CXX) $(REFFLAGS) -o $@ src/runner.cpp $(BUILD)/kernel_static.o $(BUILD)/reference.o

$(BUILD)/verify: src/verify.cpp src/common.h | $(BUILD)
	$(CXX) $(GENFLAGS) -o $@ src/verify.cpp

# 外部进程调用示例: 纯 C, 动态链接共享库。
$(BUILD)/c_client: examples/c_client.c src/kernel.h $(BUILD)/libspdsolve.so | $(BUILD)
	/usr/bin/gcc -std=c11 -O2 -Isrc -o $@ examples/c_client.c \
		-L$(BUILD) -lspdsolve -Wl,-rpath,'$$ORIGIN'

acceptance: all
	bash scripts/acceptance.sh

clean:
	rm -rf $(BUILD) data results
