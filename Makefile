.PHONY: all build test acceptance corpus clean

all:
	$(MAKE) -C glaze_kernel all

build: all

test:
	$(MAKE) -C glaze_kernel test

acceptance:
	$(MAKE) -C glaze_kernel acceptance

corpus:
	$(MAKE) -C glaze_kernel corpus

clean:
	$(MAKE) -C glaze_kernel clean
