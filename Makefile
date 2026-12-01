.PHONY: setup generate validate run verify all test clean

PYTHON ?= python3
SAMPLES ?= samples
OUT ?= outputs/run1
SEED ?= 20261202

setup:
	$(PYTHON) -m pip install -r requirements.txt

generate:
	$(PYTHON) -m brushdepth.cli generate --samples-dir $(SAMPLES) --seed $(SEED)

validate:
	$(PYTHON) -m brushdepth.cli validate --samples-dir $(SAMPLES)

run:
	$(PYTHON) -m brushdepth.cli run --samples-dir $(SAMPLES) --out $(OUT)

verify:
	$(PYTHON) -m brushdepth.cli verify --samples-dir $(SAMPLES) --run-dir $(OUT)

all:
	$(PYTHON) -m brushdepth.cli all --samples-dir $(SAMPLES) --out $(OUT) --seed $(SEED)

test:
	$(PYTHON) -m unittest discover -s tests -v

clean:
	find . -type d -name __pycache__ -prune -exec rm -rf {} +
