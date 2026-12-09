.PHONY: build release test contract verify fuzz clean

CARGO ?= cargo
PYTHON ?= python3

build:
	$(CARGO) build

release:
	bash build.sh

test:
	$(CARGO) test

contract: release
	$(PYTHON) tests/test_contract.py

verify: release
	bash scripts/run_verification.sh

matrix: release
	$(PYTHON) tools/verify_matrix.py

fuzz: release
	$(PYTHON) tools/fuzz_splits.py

clean:
	$(CARGO) clean
