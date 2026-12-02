.PHONY: setup generate validate run verify incremental inject test all clean

PYTHON ?= python3
SAMPLES ?= samples
OUT ?= outputs/run1
SEED ?= 20261203
EXPOSURE ?= 0.09
MAX_SAMPLES ?= 64

setup:
	$(PYTHON) -m pip install -r requirements.txt

generate:
	$(PYTHON) -m robotblur.cli generate --samples-dir $(SAMPLES) --seed $(SEED) --exposure $(EXPOSURE)

validate:
	$(PYTHON) -m robotblur.cli validate --samples-dir $(SAMPLES)

run:
	$(PYTHON) -m robotblur.cli run --samples-dir $(SAMPLES) --out $(OUT) \
		--exposure $(EXPOSURE) --max-samples $(MAX_SAMPLES)

verify:
	$(PYTHON) -m robotblur.cli verify --samples-dir $(SAMPLES) --run-dir $(OUT)

incremental:
	$(PYTHON) -m robotblur.cli incremental --samples-dir $(SAMPLES) \
		--work-dir outputs/verify_incremental

inject:
	$(PYTHON) -m robotblur.cli inject --case all --samples-dir $(SAMPLES) \
		--work-dir outputs/injection

test:
	$(PYTHON) -m pytest tests -v

all:
	$(PYTHON) -m robotblur.cli all --samples-dir $(SAMPLES) --out $(OUT) \
		--seed $(SEED) --exposure $(EXPOSURE) --max-samples $(MAX_SAMPLES)

clean:
	find . -type d -name __pycache__ -prune -exec rm -rf {} +
	rm -rf outputs/verify_incremental outputs/injection outputs/injection_verify
