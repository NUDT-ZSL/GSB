# 仓库根 Makefile：任务实现位于 buoy_archive/
.PHONY: all toolchain build generate verify run test clean

PROJ := buoy_archive

all:
	bash $(PROJ)/scripts/run_all.sh

toolchain:
	bash $(PROJ)/scripts/prepare_toolchain.sh

build:
	$(MAKE) -C $(PROJ) all

test:
	$(MAKE) -C $(PROJ) test

generate:
	cd $(PROJ) && ./build/buoy-gen campaign --root out/campaign --seed 20261209

verify:
	cd $(PROJ) && ./build/buoy-measure all --root out/campaign --kernel $$PWD/build/buoy-kernel --report out/reports

run: all

clean:
	$(MAKE) -C $(PROJ) clean
