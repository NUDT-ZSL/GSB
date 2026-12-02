.PHONY: setup generate validate run verify all test clean

PYTHON ?= python3
SEED ?= 20261203
SCENE ?= scene
OUT ?= outputs/run1

setup:
	$(PYTHON) -m pip install -r requirements.txt

generate:
	$(PYTHON) -m smoke_egress.cli generate --scene-dir $(SCENE) --seed $(SEED)

validate:
	$(PYTHON) -m smoke_egress.cli validate --scene-dir $(SCENE)

run:
	$(PYTHON) -m smoke_egress.cli run --scene-dir $(SCENE) --out $(OUT)

verify:
	$(PYTHON) -m smoke_egress.cli verify --scene-dir $(SCENE) --run-dir $(OUT)

all:
	$(PYTHON) -m smoke_egress.cli all --scene-dir $(SCENE) --out $(OUT) --seed $(SEED)

test:
	bash scripts/run_tests.sh

clean:
	find . -type d -name __pycache__ -prune -exec rm -rf {} +
